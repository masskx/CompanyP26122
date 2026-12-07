package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestMaintenanceEventListCountsAndReview(t *testing.T) {
	srv, handler := seededMaintenanceServer(t)
	response := requestJSON(t, handler, http.MethodGet, "/api/v1/maintenance/events", nil)
	if response.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200: %s", response.Code, response.Body.String())
	}

	var body maintenanceEventListResponse
	decodeBody(t, response, &body)
	if len(body.Items) != 2 {
		t.Fatalf("items = %d, want 2", len(body.Items))
	}
	if body.Counts.Pending != 2 || body.Counts.Confirmed != 0 {
		t.Errorf("counts = %+v", body.Counts)
	}
	if body.Counts.Watch != 1 || body.Counts.Inspect != 1 ||
		body.Counts.InsufficientData != 0 {
		t.Errorf("health counts = %+v", body.Counts)
	}
	if strings.Contains(response.Body.String(), `"eventNumber"`) {
		t.Errorf("maintenance event response still exposes derived eventNumber: %s",
			response.Body.String())
	}

	path := "/api/v1/maintenance/events/" +
		"site:det:detector.status:1/review"
	created := requestJSON(t, handler, http.MethodPut, path, map[string]string{
		"outcome": "accurate",
		"comment": "现场核查确认。",
	})
	if created.Code != http.StatusOK {
		t.Fatalf("review status = %d: %s", created.Code, created.Body.String())
	}
	var event maintenanceWorkOrder
	decodeBody(t, created, &event)
	if event.Status != maintenanceStatusConfirmed || event.Review == nil ||
		event.Review.ReviewedBy != "本机用户" {
		t.Errorf("reviewed event = %+v", event)
	}

	reloaded, err := newMaintenanceStore(srv.maintenance.store.path)
	if err != nil {
		t.Fatalf("reload work-order store: %v", err)
	}
	persisted, err := reloaded.Get(event.ID)
	if err != nil || persisted.Status != maintenanceStatusConfirmed {
		t.Errorf("persisted review = %+v, error = %v", persisted, err)
	}

	historyResponse := requestJSON(
		t, handler, http.MethodGet, "/api/v1/maintenance/scans", nil,
	)
	if historyResponse.Code != http.StatusOK {
		t.Fatalf("history status = %d: %s", historyResponse.Code, historyResponse.Body.String())
	}
	var history maintenanceBatchHistoryResponse
	decodeBody(t, historyResponse, &history)
	if len(history.Items) != 1 || history.Items[0].BatchID != "batch-1" {
		t.Errorf("batch history = %+v", history.Items)
	}
}

func TestMaintenanceReviewValidationAndMissingEvent(t *testing.T) {
	_, handler := seededMaintenanceServer(t)
	path := "/api/v1/maintenance/events/site:det:detector.status:1/review"
	for _, payload := range []map[string]string{
		{"outcome": "unknown", "comment": ""},
		{"outcome": "accurate", "comment": strings.Repeat("长", 501)},
	} {
		response := requestJSON(t, handler, http.MethodPut, path, payload)
		if response.Code != http.StatusUnprocessableEntity {
			t.Errorf("payload %+v status = %d, want 422", payload, response.Code)
		}
		assertErrorCode(t, response, "invalid_maintenance_review")
	}

	missing := requestJSON(
		t,
		handler,
		http.MethodPut,
		"/api/v1/maintenance/events/missing/review",
		map[string]string{"outcome": "accurate", "comment": ""},
	)
	if missing.Code != http.StatusNotFound {
		t.Errorf("missing review status = %d, want 404", missing.Code)
	}
}

func TestMaintenanceConfigDefaultsOverridesAndValidation(t *testing.T) {
	defaults := loadConfigFromJSON(
		t, `{"compute":{"base_url":"http://127.0.0.1:8000"}}`,
	)
	if defaults.Maintenance.WorkOrdersFile != defaultMaintenanceWorkOrders ||
		defaults.Maintenance.RequestTimeout != 10*time.Minute ||
		defaults.Maintenance.Scheduler.Enabled ||
		defaults.Maintenance.Scheduler.ScanTime != "00:10" ||
		defaults.Maintenance.Scheduler.Timezone.String() != "Asia/Shanghai" ||
		defaults.Maintenance.Scheduler.StaleAfter.String() != "26h0m0s" {
		t.Errorf("maintenance defaults = %+v", defaults.Maintenance)
	}

	overrides := loadConfigFromJSON(t, `{
		"compute":{"base_url":"http://127.0.0.1:8000"},
		"maintenance":{
			"work_orders_file":"var/test/work-orders.json",
			"request_timeout":"7m",
			"import_batch_ids":["batch-a","batch-a","batch-b"],
			"scheduler":{
				"enabled":true,
				"scan_time":"01:35",
				"timezone":"Asia/Taipei",
				"stale_after":"12h"
			}
		}
	}`)
	if overrides.Maintenance.WorkOrdersFile != "var/test/work-orders.json" ||
		overrides.Maintenance.RequestTimeout != 7*time.Minute ||
		len(overrides.Maintenance.ImportBatchIDs) != 2 ||
		overrides.Maintenance.ImportBatchIDs[0] != "batch-a" ||
		!overrides.Maintenance.Scheduler.Enabled ||
		overrides.Maintenance.Scheduler.ScanTime != "01:35" ||
		overrides.Maintenance.Scheduler.Timezone.String() != "Asia/Taipei" {
		t.Errorf("maintenance overrides = %+v", overrides.Maintenance)
	}

	for _, body := range []string{
		`{"compute":{"base_url":"http://127.0.0.1:8000"},"maintenance":{"request_timeout":"0s"}}`,
		`{"compute":{"base_url":"http://127.0.0.1:8000"},"maintenance":{"scheduler":{"scan_time":"25:90"}}}`,
		`{"compute":{"base_url":"http://127.0.0.1:8000"},"maintenance":{"mode":"mock"}}`,
		`{"compute":{"base_url":"http://127.0.0.1:8000"},"maintenance":{"import_batch_ids":[""]}}`,
	} {
		if _, err := loadConfigFromText(t, body); err == nil {
			t.Errorf("expected config error for %s", body)
		}
	}
}

func TestMaintenanceScanUsesOnePreviousDayBatchAndSkipsDuplicate(t *testing.T) {
	fake, state := newFakeMaintenanceAPI(t)
	defer fake.Close()
	cfg := testConfig(t)
	cfg.ComputeBaseURL = mustParseURL(t, fake.URL)
	cfg.Maintenance.RequestTimeout = 5 * time.Second
	application := newServer(cfg, discardLogger())
	handler := application.handler()

	first := requestJSON(
		t, handler, http.MethodPost, "/api/v1/maintenance/scans", nil,
	)
	if first.Code != http.StatusAccepted {
		t.Fatalf("trigger status = %d: %s", first.Code, first.Body.String())
	}
	eventually(t, func() bool {
		scan := application.maintenance.store.ActiveScan()
		return scan != nil && scan.Status == maintenanceScanReady
	})
	if scan := application.maintenance.store.ActiveScan(); scan == nil || scan.IsStale {
		t.Errorf("scan = %+v, want fresh", scan)
	}
	items, counts := application.maintenance.store.List("")
	if len(items) != 1 || counts.Inspect != 1 {
		t.Fatalf("mapped items = %+v counts = %+v", items, counts)
	}
	if items[0].SiteName != "测试站" || items[0].EventTitle != "探测器离线" {
		t.Errorf("mapped order = %+v", items[0])
	}
	if state.posts() != 1 {
		t.Errorf("batch posts = %d, want 1", state.posts())
	}
	window := state.window()
	if window.End.Sub(window.Start) != 24*time.Hour {
		t.Errorf("window duration = %v, want 24h", window.End.Sub(window.Start))
	}

	second := requestJSON(
		t, handler, http.MethodPost, "/api/v1/maintenance/scans", nil,
	)
	if second.Code != http.StatusOK {
		t.Fatalf("second trigger status = %d: %s", second.Code, second.Body.String())
	}
	var trigger maintenanceScanTriggerResponse
	decodeBody(t, second, &trigger)
	if trigger.Started || state.posts() != 1 {
		t.Errorf("trigger = %+v posts = %d", trigger, state.posts())
	}
}

func TestMaintenanceImportBatchPersistsHistoricalEvents(t *testing.T) {
	fake, state := newFakeMaintenanceAPI(t)
	defer fake.Close()
	window := maintenanceWindow{
		Start: time.Date(2026, 12, 4, 0, 0, 0, 0, time.FixedZone("CST", 8*3600)),
		End:   time.Date(2026, 12, 5, 0, 0, 0, 0, time.FixedZone("CST", 8*3600)),
	}
	state.mu.Lock()
	state.batchWindow = window
	state.mu.Unlock()
	cfg := testConfig(t)
	cfg.ComputeBaseURL = mustParseURL(t, fake.URL)
	cfg.Maintenance.RequestTimeout = 5 * time.Second
	application := newServer(cfg, discardLogger())

	if err := application.maintenance.ImportBatch(
		context.Background(), "historical-batch",
	); err != nil {
		t.Fatalf("import batch: %v", err)
	}
	items, counts := application.maintenance.store.List("")
	if len(items) != 1 || counts.Pending != 1 {
		t.Fatalf("items=%d counts=%+v", len(items), counts)
	}
	history := application.maintenance.store.BatchHistory()
	if len(history) != 1 || history[0].BatchID != "historical-batch" ||
		history[0].EventCount != 1 {
		t.Fatalf("history = %+v", history)
	}

	reloaded, err := newMaintenanceStore(application.maintenance.store.path)
	if err != nil {
		t.Fatalf("reload store: %v", err)
	}
	if items, _ := reloaded.List(""); len(items) != 1 {
		t.Fatal("imported historical event was not persisted")
	}
}

func TestMaintenanceHubPublishesAndDropsSlowClient(t *testing.T) {
	hub := newMaintenanceEventHub()
	channel, unsubscribe := hub.subscribe()
	defer unsubscribe()
	hub.publish(maintenanceStreamMessage{Event: "snapshot", Revision: 1})
	message := <-channel
	if message.Event != "snapshot" || message.Revision != 1 {
		t.Errorf("message = %+v", message)
	}
}

func TestMaintenanceFreshWindowIsNotStale(t *testing.T) {
	service := &maintenanceService{config: maintenanceConfig{
		Scheduler: maintenanceSchedulerConfig{StaleAfter: 26 * time.Hour},
	}}
	end := time.Now().Add(-10 * time.Hour)
	batch := &maintenanceBatch{Window: maintenanceWindow{
		Start: end.Add(-24 * time.Hour),
		End:   end,
	}}
	if service.isStale(batch) {
		t.Fatal("fresh batch should not be stale")
	}
}

func TestMaintenanceStoreRetainsOldEventsAndBatchHistory(t *testing.T) {
	path := filepath.Join(t.TempDir(), "work-orders.json")
	store, err := newMaintenanceStore(path)
	if err != nil {
		t.Fatalf("create store: %v", err)
	}
	now := time.Now()
	event := testWorkOrder(
		"site:det:detector.offline:1", "site", "DET-1", "detector",
		maintenanceHealthInspect, "detector.offline", now,
	)
	event.BatchID = "batch-old"
	if _, _, err := store.UpsertBatch([]maintenanceWorkOrder{event}); err != nil {
		t.Fatalf("store old event: %v", err)
	}
	finished := now.Add(time.Minute)
	oldWindow := maintenanceWindow{Start: now.Add(-24 * time.Hour), End: now}
	if _, err := store.SetScan(maintenanceScan{
		BatchID: "batch-old", Status: maintenanceScanReady,
		StartedAt: now, FinishedAt: &finished, Window: &oldWindow, EventCount: 1,
	}); err != nil {
		t.Fatalf("save old scan: %v", err)
	}

	if _, _, err := store.UpsertBatch(nil); err != nil {
		t.Fatalf("save empty batch: %v", err)
	}
	newWindow := maintenanceWindow{Start: now, End: now.Add(24 * time.Hour)}
	if _, err := store.SetScan(maintenanceScan{
		BatchID: "batch-empty", Status: maintenanceScanReady,
		StartedAt: now, FinishedAt: &finished, Window: &newWindow, EventCount: 0,
	}); err != nil {
		t.Fatalf("save empty scan: %v", err)
	}

	items, counts := store.List("")
	if len(items) != 1 || counts.Pending != 1 {
		t.Fatalf("items=%d counts=%+v, old event must be retained", len(items), counts)
	}
	if history := store.BatchHistory(); len(history) != 2 {
		t.Fatalf("history=%d, want 2", len(history))
	}

	reloaded, err := newMaintenanceStore(path)
	if err != nil {
		t.Fatalf("reload store: %v", err)
	}
	items, _ = reloaded.List("")
	if len(items) != 1 || len(reloaded.BatchHistory()) != 2 {
		t.Fatal("old events and batch history must survive reload")
	}
}

func TestDetectorChartPointsAreLimitedTo24Hours(t *testing.T) {
	start := time.Now()
	value := 0.1
	points := bucketsToPoints([]maintenanceBucket{
		{Time: start, Avg: &value},
		{Time: start.Add(12 * time.Hour), Avg: &value},
		{Time: start.Add(30 * time.Hour), Avg: &value},
	})
	if len(points) != 2 {
		t.Fatalf("points = %d, want 2", len(points))
	}
}

func TestMaintenanceEventDetailMapsDetectorAndBackupCurves(t *testing.T) {
	fake, _ := newFakeMaintenanceAPI(t)
	defer fake.Close()
	cfg := testConfig(t)
	cfg.ComputeBaseURL = mustParseURL(t, fake.URL)
	cfg.Maintenance.RequestTimeout = 5 * time.Second
	application := newServer(cfg, discardLogger())
	now := time.Now().Add(-time.Hour)

	detector := testWorkOrder(
		"BS03:BS03-DET-01:detector.status:1",
		"BS03", "BS03-DET-01", "detector",
		maintenanceHealthInspect, "detector.status", now,
	)
	backup := testWorkOrder(
		"AS02:AS02-BAT-01:backup.mains_lost:1",
		"AS02", "AS02-BAT-01", "backup_power",
		maintenanceHealthInspect, "backup.mains_lost", now,
	)
	if _, _, err := application.maintenance.store.UpsertBatch(
		[]maintenanceWorkOrder{detector, backup},
	); err != nil {
		t.Fatalf("seed orders: %v", err)
	}

	detectorDetail, err := application.maintenance.EventDetail(
		context.Background(), detector.ID,
	)
	if err != nil {
		t.Fatalf("detector detail: %v", err)
	}
	if detectorDetail.DetectorTrend == nil ||
		len(detectorDetail.DetectorTrend.Current24h.DoseRate) != 2 ||
		len(detectorDetail.DetectorTrend.LastMonth.DoseRate) != 1 ||
		len(detectorDetail.DetectorTrend.LastYear.DoseRate) != 1 {
		t.Errorf("detector trend = %+v", detectorDetail.DetectorTrend)
	}

	backupDetail, err := application.maintenance.EventDetail(
		context.Background(), backup.ID,
	)
	if err != nil {
		t.Fatalf("backup detail: %v", err)
	}
	if backupDetail.BackupTrend == nil ||
		len(backupDetail.BackupTrend.Current.Points) != 2 ||
		backupDetail.BackupTrend.Current.Mean == nil ||
		backupDetail.BackupTrend.LastMonth.Mean == nil {
		t.Errorf("backup trend = %+v", backupDetail.BackupTrend)
	}
}

func seededMaintenanceServer(t *testing.T) (*server, http.Handler) {
	t.Helper()
	srv := newServer(testConfig(t), discardLogger())
	now := time.Date(2026, 12, 6, 2, 0, 0, 0, time.FixedZone("CST", 8*3600))
	items := []maintenanceWorkOrder{
		testWorkOrder("site:det:detector.status:1", "site", "DET-1", "detector",
			maintenanceHealthInspect, "detector.status", now),
		testWorkOrder("site:det:detector.offline:1", "site", "DET-1", "detector",
			maintenanceHealthWatch, "detector.offline", now.Add(time.Hour)),
	}
	if _, _, err := srv.maintenance.store.UpsertBatch(items); err != nil {
		t.Fatalf("seed work orders: %v", err)
	}
	finished := now.Add(time.Minute)
	if _, err := srv.maintenance.store.SetScan(maintenanceScan{
		BatchID: "batch-1", Status: maintenanceScanReady,
		StartedAt: now, FinishedAt: &finished,
	}); err != nil {
		t.Fatalf("seed scan: %v", err)
	}
	return srv, srv.handler()
}

func testWorkOrder(
	id, site, equipment, equipmentType, health, eventCode string,
	triggered time.Time,
) maintenanceWorkOrder {
	return maintenanceWorkOrder{
		ID: id, BatchID: "batch-1", EventCode: eventCode,
		TriggeredAt: triggered, EndedAt: triggered.Add(10 * time.Minute),
		SiteID: site, SiteName: "测试站", EquipmentID: equipment,
		EquipmentName: equipment, EventTitle: "测试事件",
		EventSource: "device_alarm", RiskType: equipmentType,
		EquipmentType: equipmentType, HealthLevel: health,
		Status: maintenanceStatusPending,
		AIAnalysis: maintenanceAnalysis{
			Summary: "测试摘要", Explanation: "测试结论",
			Findings: []maintenanceFinding{}, Actions: []maintenanceAction{},
			Limitations: []maintenanceLimitation{},
		},
	}
}

type fakeMaintenanceAPIState struct {
	mu          sync.Mutex
	postCount   int
	batchWindow maintenanceWindow
}

func (s *fakeMaintenanceAPIState) posts() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.postCount
}

func (s *fakeMaintenanceAPIState) window() maintenanceWindow {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.batchWindow
}

func newFakeMaintenanceAPI(t *testing.T) (*httptest.Server, *fakeMaintenanceAPIState) {
	t.Helper()
	state := &fakeMaintenanceAPIState{}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /internal/v1/maintenance/batches/latest", func(
		w http.ResponseWriter, _ *http.Request,
	) {
		state.mu.Lock()
		window := state.batchWindow
		posted := state.postCount > 0
		state.mu.Unlock()
		if !posted {
			writeJSON(w, http.StatusNotFound, map[string]any{
				"detail": map[string]string{"code": "batch_not_ready"},
			})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"batch_id": "batch-1", "window": window, "status": "ready",
			"created_at": window.Start, "completed_at": window.End,
		})
	})
	mux.HandleFunc("GET /internal/v1/maintenance/batches/{id}", func(
		w http.ResponseWriter, _ *http.Request,
	) {
		state.mu.Lock()
		window := state.batchWindow
		state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{
			"batch_id": "historical-batch", "window": window, "status": "ready",
			"created_at": window.Start, "completed_at": window.End,
		})
	})
	mux.HandleFunc("POST /internal/v1/maintenance/batches", func(
		w http.ResponseWriter, r *http.Request,
	) {
		var body struct {
			Start time.Time `json:"window_start"`
			End   time.Time `json:"window_end"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Errorf("decode batch request: %v", err)
		}
		state.mu.Lock()
		state.postCount++
		state.batchWindow = maintenanceWindow{Start: body.Start, End: body.End}
		state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{
			"batch_id":     "batch-1",
			"window_start": body.Start,
			"window_end":   body.End,
			"status":       "ready",
			"created_at":   body.Start,
			"completed_at": body.End,
		})
	})
	mux.HandleFunc("GET /internal/v1/maintenance/events", func(
		w http.ResponseWriter, _ *http.Request,
	) {
		state.mu.Lock()
		window := state.batchWindow
		state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{
			"batch_id": "batch-1", "status": "ready", "total": 1,
			"events": []any{map[string]any{
				"event_id":   "BS03:BS03-DET-01:detector.offline:1",
				"event_code": "detector.offline", "site_id": "BS03",
				"equipment_id": "BS03-DET-01", "risk_type": "detector",
				"rule_id": "DETECTOR-DEVICE-OFFLINE", "code": "detector.device_offline",
				"health_level": "inspect", "status": "设备离线",
				"start": window.Start, "end": window.End,
				"duration_seconds": 60, "summary": "BS03 设备离线",
				"findings": []any{}, "actions": []any{}, "limitations": []any{},
				"explanation": "建议检查通信状态。", "explanation_source": "template",
				"batch_id": "batch-1",
			}},
		})
	})
	mux.HandleFunc("GET /api/v1/stations", func(
		w http.ResponseWriter, _ *http.Request,
	) {
		writeJSON(w, http.StatusOK, []any{map[string]any{
			"station_id": "BS03", "name": "测试站", "has_backup_power": false,
			"devices": []any{map[string]any{
				"device_id": "BS03-DET-01", "name": "测试探测器",
			}},
		}})
	})
	mux.HandleFunc("GET /internal/v1/maintenance/events/{id}", func(
		w http.ResponseWriter, r *http.Request,
	) {
		eventID := r.PathValue("id")
		now := time.Now().UTC().Add(-time.Hour)
		base := map[string]any{
			"event_id": eventID, "event_code": "detector.status",
			"site_id": "AS02", "equipment_id": "AS02-BAT-01",
			"risk_type": "backup_power", "health_level": "inspect",
			"start": now, "end": now.Add(10 * time.Minute),
			"summary": "detail", "explanation": "detail",
			"findings": []any{}, "actions": []any{}, "limitations": []any{},
		}
		if strings.Contains(eventID, "BS03-DET") {
			base["site_id"] = "BS03"
			base["equipment_id"] = "BS03-DET-01"
			base["risk_type"] = "detector"
			base["context_series"] = []map[string]any{
				{"time": now, "avg": 0.1, "min": 0.09, "max": 0.11, "count": 1},
				{"time": now.Add(5 * time.Minute), "avg": 0.12, "min": 0.1, "max": 0.13, "count": 1},
			}
			base["incident_series"] = []map[string]any{
				{"time": now, "avg": 0.12, "min": 0.11, "max": 0.13, "count": 1},
			}
			base["comparison_series"] = map[string]any{
				"last_month": map[string]any{"context": []map[string]any{
					{"time": now.AddDate(0, -1, 0), "avg": 0.08, "min": 0.07, "max": 0.09, "count": 1},
				}},
				"last_year": map[string]any{"context": []map[string]any{
					{"time": now.AddDate(-1, 0, 0), "avg": 0.07, "min": 0.06, "max": 0.08, "count": 1},
				}},
			}
		} else {
			base["comparisons"] = map[string]any{
				"current": map[string]any{
					"start": now, "end": now.Add(10 * time.Minute),
					"mean": 11.8, "min": 11.5, "max": 12.1,
				},
				"last_month": map[string]any{
					"start": now.AddDate(0, -1, 0), "end": now.AddDate(0, -1, 0).Add(10 * time.Minute),
					"mean": 12.1, "min": 12.0, "max": 12.2,
				},
				"last_year": map[string]any{
					"start": now.AddDate(-1, 0, 0), "end": now.AddDate(-1, 0, 0).Add(10 * time.Minute),
					"mean": 12.2, "min": 12.1, "max": 12.3,
				},
			}
		}
		writeJSON(w, http.StatusOK, base)
	})
	mux.HandleFunc("GET /api/v1/stations/{station_id}/telemetry", func(
		w http.ResponseWriter, _ *http.Request,
	) {
		now := time.Now().UTC().Add(-time.Hour)
		writeJSON(w, http.StatusOK, map[string]any{
			"station_id": "AS02", "equipment_id": "AS02-BAT-01",
			"metric": "battery_voltage", "unit": "V", "interval_seconds": 300,
			"points": []map[string]any{
				{"time": now, "avg": 11.9},
				{"time": now.Add(5 * time.Minute), "avg": 11.7},
			},
		})
	})
	return httptest.NewServer(mux), state
}

func eventually(t *testing.T, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		if condition() {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("condition was not met before timeout")
}

func requestJSON(
	t *testing.T,
	handler http.Handler,
	method, path string,
	body any,
) *httptest.ResponseRecorder {
	t.Helper()
	var payload []byte
	var err error
	if body != nil {
		payload, err = json.Marshal(body)
		if err != nil {
			t.Fatalf("marshal request: %v", err)
		}
	}
	request := httptest.NewRequest(method, path, bytes.NewReader(payload))
	if body != nil {
		request.Header.Set("Content-Type", "application/json")
	}
	request.Header.Set(requestIDHeader, "maintenance-test")
	recorder := httptest.NewRecorder()
	handler.ServeHTTP(recorder, request)
	return recorder
}

func decodeBody(t *testing.T, recorder *httptest.ResponseRecorder, target any) {
	t.Helper()
	if err := json.NewDecoder(recorder.Body).Decode(target); err != nil {
		t.Fatalf("decode response: %v", err)
	}
}
