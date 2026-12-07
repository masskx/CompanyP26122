package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var errMaintenanceScanRunning = errors.New("maintenance scan already running")

type maintenanceService struct {
	config  maintenanceConfig
	client  *maintenanceClient
	store   *maintenanceStore
	hub     *maintenanceEventHub
	logger  *slog.Logger
	running atomic.Bool

	startOnce   sync.Once
	lifecycleMu sync.RWMutex
	lifecycle   context.Context
	wg          sync.WaitGroup
}

func newMaintenanceService(
	cfg config,
	logger *slog.Logger,
) *maintenanceService {
	if logger == nil {
		logger = slog.Default()
	}
	store, err := newMaintenanceStore(cfg.Maintenance.WorkOrdersFile)
	if err != nil {
		logger.Error("could not load maintenance work-order store", "error", err)
		store = &maintenanceStore{
			path:       cfg.Maintenance.WorkOrdersFile,
			batches:    make(map[string]maintenanceBatchRecord),
			workOrders: make(map[string]maintenanceWorkOrder),
		}
		message := err.Error()
		now := time.Now()
		store.scan = &maintenanceScan{
			Status:     maintenanceScanFailed,
			StartedAt:  now,
			FinishedAt: &now,
			Error:      &message,
		}
	}
	return &maintenanceService{
		config: cfg.Maintenance,
		client: newMaintenanceClient(cfg.ComputeBaseURL, cfg.ComputeAPIKey),
		store:  store,
		hub:    newMaintenanceEventHub(),
		logger: logger,
	}
}

func (s *maintenanceService) Start(ctx context.Context) {
	s.startOnce.Do(func() {
		s.lifecycleMu.Lock()
		s.lifecycle = ctx
		s.lifecycleMu.Unlock()

		s.wg.Add(1)
		go func() {
			defer s.wg.Done()
			for _, batchID := range s.config.ImportBatchIDs {
				if ctx.Err() != nil {
					return
				}
				if err := s.ImportBatch(ctx, batchID); err != nil {
					s.logger.Error(
						"could not import historical maintenance batch",
						"batch_id", batchID,
						"error", err,
					)
				}
			}
			s.runScheduled(ctx)
		}()
		if s.config.Scheduler.Enabled {
			s.wg.Add(1)
			go func() {
				defer s.wg.Done()
				s.schedulerLoop(ctx)
			}()
		}
	})
}

func (s *maintenanceService) ImportBatch(ctx context.Context, batchID string) error {
	requestCtx, cancel := context.WithTimeout(ctx, s.config.RequestTimeout)
	defer cancel()

	batch, err := s.client.Batch(requestCtx, batchID)
	if err != nil {
		return err
	}
	if batch.Status != maintenanceScanReady && batch.Status != maintenanceScanPartial {
		return fmt.Errorf("maintenance batch %s is %s, not ready or partial", batchID, batch.Status)
	}
	events, err := s.client.ListEvents(requestCtx, batch.BatchID)
	if err != nil {
		return err
	}
	stations, err := s.client.Stations(requestCtx)
	if err != nil {
		return err
	}
	workOrders := mapMaintenanceWorkOrders(events, stations)
	_, created, err := s.store.UpsertBatch(workOrders)
	if err != nil {
		return err
	}

	window := batch.normalizedWindow()
	record := maintenanceBatchRecord{
		BatchID:     batch.BatchID,
		Status:      batch.Status,
		StartedAt:   batch.CreatedAt,
		FinishedAt:  batch.CompletedAt,
		Error:       batch.Error,
		Window:      &window,
		EventCount:  len(events),
		ProcessedAt: time.Now(),
	}
	snapshot, err := s.store.RecordBatch(record)
	if err != nil {
		return err
	}
	s.publishSnapshot(snapshot)
	for _, event := range created {
		s.publishEvent(event)
	}
	return nil
}

func (s *maintenanceService) Wait() {
	s.wg.Wait()
	s.hub.close()
}

func (s *maintenanceService) backgroundContext() context.Context {
	s.lifecycleMu.RLock()
	defer s.lifecycleMu.RUnlock()
	if s.lifecycle != nil {
		return s.lifecycle
	}
	return context.Background()
}

func (s *maintenanceService) Trigger(ctx context.Context) (
	*maintenanceScan, bool, error,
) {
	if !s.running.CompareAndSwap(false, true) {
		return nil, false, errMaintenanceScanRunning
	}

	window := previousNaturalDay(time.Now(), s.config.Scheduler.Timezone)
	checkCtx, cancel := context.WithTimeout(ctx, 20*time.Second)
	latest, latestErr := s.client.LatestBatch(checkCtx)
	cancel()
	if latestErr == nil && latest != nil &&
		windowsEqual(latest.normalizedWindow(), window) {
		scan := s.store.ActiveScan()
		if scan != nil && scan.BatchID == latest.BatchID &&
			(scan.Status == maintenanceScanReady || scan.Status == maintenanceScanPartial) {
			s.running.Store(false)
			return scan, false, nil
		}
	}

	scan, err := s.startLocked(s.backgroundContext(), window)
	if err != nil {
		s.running.Store(false)
		return nil, false, err
	}
	return scan, true, nil
}

func (s *maintenanceService) runScheduled(ctx context.Context) {
	if !s.running.CompareAndSwap(false, true) {
		return
	}
	window := previousNaturalDay(time.Now(), s.config.Scheduler.Timezone)
	if _, err := s.startLocked(ctx, window); err != nil {
		s.running.Store(false)
		s.logger.Error("could not start maintenance scan", "error", err)
	}
}

func (s *maintenanceService) startLocked(
	ctx context.Context,
	window maintenanceWindow,
) (*maintenanceScan, error) {
	now := time.Now()
	scan := maintenanceScan{
		Status:    maintenanceScanRunning,
		StartedAt: now,
		Window:    &window,
	}
	if _, err := s.store.SetScan(scan); err != nil {
		return nil, err
	}
	s.publishSnapshot(s.store.Snapshot())

	s.wg.Add(1)
	go func() {
		defer s.wg.Done()
		defer s.running.Store(false)
		s.executeScan(ctx, window)
	}()
	return &scan, nil
}

func (s *maintenanceService) executeScan(ctx context.Context, window maintenanceWindow) {
	requestCtx, cancel := context.WithTimeout(ctx, s.config.RequestTimeout)
	defer cancel()

	latest, err := s.client.LatestBatch(requestCtx)
	if err != nil {
		s.finishFailed(requestCtx, "", window, err)
		return
	}

	var batch *maintenanceBatch
	if latest != nil && windowsEqual(latest.normalizedWindow(), window) {
		batch = latest
	} else {
		batch, err = s.client.RunBatch(requestCtx, window)
		if err != nil && batch == nil {
			s.finishFailed(requestCtx, "", window, err)
			return
		}
	}
	if batch == nil {
		s.finishFailed(requestCtx, "", window, errors.New("maintenance batch was not returned"))
		return
	}
	if batch.Status == maintenanceScanFailed {
		message := "maintenance batch failed"
		if batch.Error != nil && strings.TrimSpace(*batch.Error) != "" {
			message = *batch.Error
		}
		s.finishScan(maintenanceScan{
			BatchID:    batch.BatchID,
			Status:     maintenanceScanFailed,
			StartedAt:  scanStartedAt(s.store.ActiveScan()),
			FinishedAt: timePointer(time.Now()),
			Error:      &message,
			IsStale:    s.isStale(batch),
			Window:     &window,
			EventCount: len(batch.Events),
		})
		return
	}

	events, err := s.client.ListEvents(requestCtx, batch.BatchID)
	if err != nil {
		s.finishFailed(requestCtx, batch.BatchID, window, err)
		return
	}
	stations, err := s.client.Stations(requestCtx)
	if err != nil {
		s.finishFailed(requestCtx, batch.BatchID, window, err)
		return
	}

	workOrders := mapMaintenanceWorkOrders(events, stations)
	snapshot, created, err := s.store.UpsertBatch(workOrders)
	if err != nil {
		s.finishFailed(requestCtx, batch.BatchID, window, err)
		return
	}

	message := ""
	if batch.Error != nil {
		message = *batch.Error
	}
	status := batch.Status
	if status != maintenanceScanReady && status != maintenanceScanPartial {
		status = maintenanceScanFailed
	}
	scan := maintenanceScan{
		BatchID:    batch.BatchID,
		Status:     status,
		StartedAt:  scanStartedAt(s.store.ActiveScan()),
		FinishedAt: timePointer(time.Now()),
		Error:      optionalString(message),
		IsStale:    s.isStale(batch),
		Window:     &window,
		EventCount: len(events),
	}
	snapshot, err = s.store.SetScan(scan)
	if err != nil {
		s.logger.Error("could not save maintenance scan", "error", err)
	}
	s.publishSnapshot(snapshot)
	for _, event := range created {
		s.publishEvent(event)
	}
}

func (s *maintenanceService) finishFailed(
	_ context.Context,
	batchID string,
	window maintenanceWindow,
	err error,
) {
	message := err.Error()
	now := time.Now()
	s.finishScan(maintenanceScan{
		BatchID:    batchID,
		Status:     maintenanceScanFailed,
		StartedAt:  scanStartedAt(s.store.ActiveScan()),
		FinishedAt: &now,
		Error:      &message,
		Window:     &window,
	})
}

func (s *maintenanceService) finishScan(scan maintenanceScan) {
	snapshot, err := s.store.SetScan(scan)
	if err != nil {
		s.logger.Error("could not save failed maintenance scan", "error", err)
		return
	}
	s.publishSnapshot(snapshot)
}

func (s *maintenanceService) EventDetail(
	ctx context.Context,
	id string,
) (maintenanceWorkOrder, error) {
	event, err := s.store.Get(id)
	if err != nil {
		return maintenanceWorkOrder{}, err
	}

	requestCtx, cancel := context.WithTimeout(ctx, s.config.RequestTimeout)
	defer cancel()
	detail, err := s.client.EventDetail(requestCtx, id)
	if err != nil {
		return maintenanceWorkOrder{}, err
	}

	switch event.EquipmentType {
	case "detector":
		event.DetectorTrend = mapDetectorTrend(detail)
	case "backup_power":
		event.BackupTrend = s.mapBackupTrend(requestCtx, detail)
	}
	return event, nil
}

func (s *maintenanceService) mapBackupTrend(
	ctx context.Context,
	detail *maintenanceEventDetail,
) *maintenanceBackupTrend {
	periods := comparisonPeriods(detail)
	trend := &maintenanceBackupTrend{}
	type periodTarget struct {
		period maintenanceComparisonPeriod
		target *maintenanceVoltageStats
	}
	targets := []periodTarget{
		{periods.Current, &trend.Current},
		{periods.LastMonth, &trend.LastMonth},
		{periods.LastYear, &trend.LastYear},
	}
	for _, item := range targets {
		start, end := comparisonWindow(item.period, detail.Start, detail.End)
		points, err := s.client.BatteryVoltage(
			ctx, detail.SiteID, detail.EquipmentID, start, end,
		)
		if err != nil {
			s.logger.Warn(
				"could not load backup voltage curve",
				"event_id", detail.EventID,
				"error", err,
			)
		}
		*item.target = buildVoltageStats(start, end, item.period, points)
	}
	return trend
}

func (s *maintenanceService) publishSnapshot(snapshot maintenanceSnapshot) {
	if s.hub != nil {
		s.hub.publish(maintenanceStreamMessage{
			Event:    "snapshot",
			Revision: snapshot.Revision,
			Data:     snapshot,
		})
		s.hub.publish(maintenanceStreamMessage{
			Event:    "scan.updated",
			Revision: snapshot.Revision,
			Data:     maintenanceScanResponse{Scan: snapshot.Scan},
		})
	}
}

func (s *maintenanceService) publishEvent(event maintenanceWorkOrder) {
	if s.hub == nil {
		return
	}
	snapshot := s.store.Snapshot()
	s.hub.publish(maintenanceStreamMessage{
		Event:    "event.upserted",
		Revision: snapshot.Revision,
		Data: maintenanceEventStreamPayload{
			Event:  event,
			Counts: snapshot.Counts,
		},
	})
}

func (s *maintenanceService) schedulerLoop(ctx context.Context) {
	for {
		now := time.Now().In(s.config.Scheduler.Timezone)
		next := nextScanTime(now, s.config.Scheduler)
		timer := time.NewTimer(time.Until(next))
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
			s.runScheduled(ctx)
		}
	}
}

func (s *maintenanceService) isStale(batch *maintenanceBatch) bool {
	if batch == nil || s.config.Scheduler.StaleAfter <= 0 {
		return false
	}
	return time.Since(batch.normalizedWindow().End) > s.config.Scheduler.StaleAfter
}

func previousNaturalDay(now time.Time, location *time.Location) maintenanceWindow {
	if location == nil {
		location = time.FixedZone("CST", 8*60*60)
	}
	localNow := now.In(location)
	today := time.Date(
		localNow.Year(), localNow.Month(), localNow.Day(),
		0, 0, 0, 0, location,
	)
	start := today.AddDate(0, 0, -1)
	return maintenanceWindow{Start: start.UTC(), End: today.UTC()}
}

func nextScanTime(now time.Time, scheduler maintenanceSchedulerConfig) time.Time {
	location := scheduler.Timezone
	if location == nil {
		location = time.FixedZone("CST", 8*60*60)
	}
	hour, minute := 0, 10
	if parsed, err := time.Parse("15:04", scheduler.ScanTime); err == nil {
		hour, minute = parsed.Hour(), parsed.Minute()
	}
	localNow := now.In(location)
	next := time.Date(
		localNow.Year(), localNow.Month(), localNow.Day(),
		hour, minute, 0, 0, location,
	)
	if !next.After(localNow) {
		next = next.AddDate(0, 0, 1)
	}
	return next
}

func windowsEqual(left, right maintenanceWindow) bool {
	return left.Start.Equal(right.Start) && left.End.Equal(right.End)
}

func mapMaintenanceWorkOrders(
	events []maintenanceUpstreamEvent,
	stations []maintenanceStation,
) []maintenanceWorkOrder {
	byID := make(map[string]maintenanceStation, len(stations))
	for _, station := range stations {
		byID[station.StationID] = station
	}
	orders := make([]maintenanceWorkOrder, 0, len(events))
	for _, event := range events {
		station, ok := byID[event.SiteID]
		siteName := event.SiteID
		equipmentName := event.EquipmentID
		if ok {
			siteName = station.Name
			equipmentName = stationEquipmentName(station, event.EquipmentID)
		}
		orders = append(orders, maintenanceWorkOrder{
			ID:               event.EventID,
			BatchID:          event.BatchID,
			EventCode:        event.EventCode,
			TriggeredAt:      event.Start,
			EndedAt:          event.End,
			DurationSeconds:  event.DurationSeconds,
			SiteID:           event.SiteID,
			SiteName:         siteName,
			EquipmentID:      event.EquipmentID,
			EquipmentName:    equipmentName,
			EventTitle:       maintenanceEventTitle(event),
			EventSource:      maintenanceEventSource(event),
			RiskType:         event.RiskType,
			EquipmentType:    event.RiskType,
			HealthLevel:      event.HealthLevel,
			Status:           maintenanceStatusPending,
			OpenAtStart:      event.OpenAtStart,
			OpenAtEnd:        event.OpenAtEnd,
			AIAnalysis:       mapMaintenanceAnalysis(event),
			Comparisons:      presentRaw(event.Comparisons),
			VoltageTrend:     presentRaw(event.VoltageTrend),
			BatteryJudgement: presentRaw(event.BatteryJudgement),
		})
	}
	return orders
}

func stationEquipmentName(station maintenanceStation, equipmentID string) string {
	for _, device := range station.Devices {
		if device.DeviceID == equipmentID {
			return equipmentID + " " + device.Name
		}
	}
	if equipmentID == station.BackupPowerID {
		return equipmentID + " 备电系统"
	}
	if equipmentID == station.EnvironmentID {
		return equipmentID + " 环境采集单元"
	}
	return equipmentID
}

func maintenanceEventTitle(event maintenanceUpstreamEvent) string {
	switch event.EventCode {
	case "detector.offline", "detector.device_offline":
		return "探测器离线"
	case "detector.status", "detector.device_alarm":
		return "探测器状态异常"
	case "detector.communication_lost":
		return "探测器通信中断"
	case "detector.device_fault":
		return "探测器设备故障"
	case "backup.mains_lost":
		return "市电丢失"
	}
	if event.Status != "" {
		return event.Status
	}
	if event.Code != "" {
		return event.Code
	}
	return "设备维护事件"
}

func maintenanceEventSource(event maintenanceUpstreamEvent) string {
	switch event.EventCode {
	case "backup.mains_lost":
		return "run_trend"
	case "detector.status":
		return "monitoring_anomaly"
	default:
		return "device_alarm"
	}
}

func mapMaintenanceAnalysis(event maintenanceUpstreamEvent) maintenanceAnalysis {
	findings := make([]maintenanceFinding, 0, len(event.Findings))
	for _, finding := range event.Findings {
		findings = append(findings, maintenanceFinding{
			RuleID:        finding.RuleID,
			Code:          finding.Code,
			Severity:      finding.Severity,
			Metric:        finding.Metric,
			Observed:      finding.Observed,
			Baseline:      finding.Baseline,
			ChangePercent: finding.ChangePercent,
			Window:        finding.Window,
			Message:       finding.Message,
			SourceRefs:    finding.SourceRefs,
		})
	}
	actions := make([]maintenanceAction, 0, len(event.Actions))
	for _, action := range event.Actions {
		actions = append(actions, maintenanceAction{
			ActionCode:                action.ActionCode,
			Priority:                  action.Priority,
			Text:                      action.Text,
			RequiresHumanConfirmation: action.RequiresHumanConfirmation,
		})
	}
	limitations := make([]maintenanceLimitation, 0, len(event.Limitations))
	for _, limitation := range event.Limitations {
		limitations = append(limitations, maintenanceLimitation{
			Code:    limitation.Code,
			Text:    limitation.Text,
			Affects: limitation.Affects,
		})
	}
	return maintenanceAnalysis{
		Summary:           event.Summary,
		Explanation:       event.Explanation,
		ExplanationSource: event.ExplanationSource,
		Findings:          findings,
		Actions:           actions,
		Limitations:       limitations,
	}
}

func presentRaw(value json.RawMessage) json.RawMessage {
	text := strings.TrimSpace(string(value))
	if text == "" || text == "null" {
		return nil
	}
	return value
}

func mapDetectorTrend(detail *maintenanceEventDetail) *maintenanceDetectorTrend {
	trend := &maintenanceDetectorTrend{}
	trend.Current24h = maintenanceDetectorPeriod{
		DoseRate: bucketsToPoints(detail.ContextSeries),
		Incident: bucketsToPoints(detail.IncidentSeries),
	}
	if month, ok := detail.ComparisonSeries["last_month"]; ok {
		trend.LastMonth.DoseRate = bucketsToPoints(month.Context)
	}
	if year, ok := detail.ComparisonSeries["last_year"]; ok {
		trend.LastYear.DoseRate = bucketsToPoints(year.Context)
	}
	return trend
}

func bucketsToPoints(buckets []maintenanceBucket) []maintenanceTimeSeriesPoint {
	points := make([]maintenanceTimeSeriesPoint, 0, len(buckets))
	var cutoff time.Time
	for _, bucket := range buckets {
		if cutoff.IsZero() {
			cutoff = bucket.Time.Add(24 * time.Hour)
		}
		if bucket.Time.After(cutoff) {
			continue
		}
		points = append(points, maintenanceTimeSeriesPoint{
			Time:  bucket.Time,
			Value: bucket.Avg,
		})
	}
	return points
}

func comparisonPeriods(detail *maintenanceEventDetail) maintenanceComparisonPayload {
	var comparisons maintenanceComparisonPayload
	if len(detail.Comparisons) == 0 || string(detail.Comparisons) == "null" {
		return comparisons
	}
	_ = json.Unmarshal(detail.Comparisons, &comparisons)
	return comparisons
}

func comparisonWindow(
	period maintenanceComparisonPeriod,
	defaultStart, defaultEnd time.Time,
) (time.Time, time.Time) {
	start, end := defaultStart, defaultEnd
	if period.Start != nil {
		start = *period.Start
	}
	if period.End != nil {
		end = *period.End
	}
	return start, end
}

func buildVoltageStats(
	start, end time.Time,
	period maintenanceComparisonPeriod,
	points []maintenanceTimeSeriesPoint,
) maintenanceVoltageStats {
	stats := maintenanceVoltageStats{
		Start:  start,
		End:    end,
		Mean:   period.Mean,
		Min:    period.Min,
		Max:    period.Max,
		Points: points,
	}
	if len(points) == 0 {
		return stats
	}
	first := points[0].Value
	last := points[len(points)-1].Value
	stats.First = first
	stats.Last = last
	if first != nil && last != nil {
		change := *last - *first
		stats.Change = &change
		hours := end.Sub(start).Hours()
		if hours > 0 {
			perHour := change / hours
			stats.PerHour = &perHour
		}
	}
	return stats
}

func scanStartedAt(scan *maintenanceScan) time.Time {
	if scan != nil && !scan.StartedAt.IsZero() {
		return scan.StartedAt
	}
	return time.Now()
}

func timePointer(value time.Time) *time.Time {
	return &value
}

func optionalString(value string) *string {
	if strings.TrimSpace(value) == "" {
		return nil
	}
	return &value
}
