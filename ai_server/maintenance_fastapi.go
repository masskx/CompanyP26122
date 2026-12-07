package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

const maintenanceMaxResponseBytes = 32 * 1024 * 1024

type maintenanceClient struct {
	baseURL *url.URL
	apiKey  string
	client  *http.Client
}

type maintenanceUpstreamError struct {
	Status  int
	Code    string
	Message string
}

func (e *maintenanceUpstreamError) Error() string {
	if e.Code != "" {
		return fmt.Sprintf("%s: %s", e.Code, e.Message)
	}
	return e.Message
}

type maintenanceBatch struct {
	BatchID       string                     `json:"batch_id"`
	Window        maintenanceWindow          `json:"window"`
	WindowStart   time.Time                  `json:"window_start"`
	WindowEnd     time.Time                  `json:"window_end"`
	DataCutoff    *time.Time                 `json:"data_cutoff"`
	MQTTWatermark *string                    `json:"mqtt_watermark"`
	Status        string                     `json:"status"`
	Versions      map[string]any             `json:"versions"`
	Error         *string                    `json:"error"`
	CreatedAt     time.Time                  `json:"created_at"`
	CompletedAt   *time.Time                 `json:"completed_at"`
	IsStale       bool                       `json:"is_stale"`
	Events        []maintenanceUpstreamEvent `json:"events"`
}

func (b *maintenanceBatch) normalizedWindow() maintenanceWindow {
	if !b.Window.Start.IsZero() || !b.Window.End.IsZero() {
		return b.Window
	}
	return maintenanceWindow{Start: b.WindowStart, End: b.WindowEnd}
}

type maintenanceStation struct {
	StationID      string                  `json:"station_id"`
	Name           string                  `json:"name"`
	HasBackupPower bool                    `json:"has_backup_power"`
	BackupPowerID  string                  `json:"backup_power_id"`
	EnvironmentID  string                  `json:"environment_id"`
	Devices        []maintenanceStationDev `json:"devices"`
}

type maintenanceStationDev struct {
	DeviceID string `json:"device_id"`
	Name     string `json:"name"`
}

type maintenanceUpstreamEvent struct {
	EventID           string                    `json:"event_id"`
	EventCode         string                    `json:"event_code"`
	SiteID            string                    `json:"site_id"`
	EquipmentID       string                    `json:"equipment_id"`
	RiskType          string                    `json:"risk_type"`
	RuleID            string                    `json:"rule_id"`
	Code              string                    `json:"code"`
	HealthLevel       string                    `json:"health_level"`
	Status            string                    `json:"status"`
	Start             time.Time                 `json:"start"`
	End               time.Time                 `json:"end"`
	DurationSeconds   int                       `json:"duration_seconds"`
	OpenAtStart       bool                      `json:"open_at_start"`
	OpenAtEnd         bool                      `json:"open_at_end"`
	Summary           string                    `json:"summary"`
	Findings          []maintenanceUpFinding    `json:"findings"`
	Actions           []maintenanceUpAction     `json:"actions"`
	Limitations       []maintenanceUpLimitation `json:"limitations"`
	Explanation       string                    `json:"explanation"`
	ExplanationSource string                    `json:"explanation_source"`
	BatchID           string                    `json:"batch_id"`
	Comparisons       json.RawMessage           `json:"comparisons"`
	WorkOrder         json.RawMessage           `json:"work_order"`
	VoltageTrend      json.RawMessage           `json:"voltage_trend"`
	BatteryJudgement  json.RawMessage           `json:"battery_judgement"`
}

type maintenanceUpFinding struct {
	RuleID        string   `json:"rule_id"`
	Code          string   `json:"code"`
	Severity      string   `json:"severity"`
	Metric        string   `json:"metric"`
	Observed      *float64 `json:"observed"`
	Baseline      *float64 `json:"baseline"`
	ChangePercent *float64 `json:"change_percent"`
	Window        string   `json:"window"`
	Message       string   `json:"message"`
	SourceRefs    []string `json:"source_refs"`
}

type maintenanceUpAction struct {
	ActionCode                string `json:"action_code"`
	Priority                  string `json:"priority"`
	Text                      string `json:"text"`
	RequiresHumanConfirmation bool   `json:"requires_human_confirmation"`
}

type maintenanceUpLimitation struct {
	Code    string `json:"code"`
	Text    string `json:"text"`
	Affects string `json:"affects"`
}

type maintenanceEventList struct {
	BatchID string                     `json:"batch_id"`
	Status  string                     `json:"status"`
	Window  maintenanceWindow          `json:"window"`
	Total   int                        `json:"total"`
	Events  []maintenanceUpstreamEvent `json:"events"`
}

type maintenanceBucket struct {
	Time       time.Time `json:"time"`
	Avg        *float64  `json:"avg"`
	Min        *float64  `json:"min"`
	Max        *float64  `json:"max"`
	Count      int       `json:"count"`
	InIncident bool      `json:"in_incident"`
}

type maintenanceTelemetryPoint struct {
	Time time.Time `json:"time"`
	Avg  *float64  `json:"avg"`
}

type maintenanceTelemetryResponse struct {
	StationID       string                      `json:"station_id"`
	EquipmentID     string                      `json:"equipment_id"`
	Metric          string                      `json:"metric"`
	Unit            string                      `json:"unit"`
	IntervalSeconds int                         `json:"interval_seconds"`
	Points          []maintenanceTelemetryPoint `json:"points"`
}

type maintenanceComparisonPeriod struct {
	Start *time.Time `json:"start"`
	End   *time.Time `json:"end"`
	Mean  *float64   `json:"mean"`
	Min   *float64   `json:"min"`
	Max   *float64   `json:"max"`
}

type maintenanceComparisonPayload struct {
	Current   maintenanceComparisonPeriod `json:"current"`
	LastMonth maintenanceComparisonPeriod `json:"last_month"`
	LastYear  maintenanceComparisonPeriod `json:"last_year"`
}

type maintenanceComparisonSeries struct {
	Context []maintenanceBucket `json:"context"`
}

type maintenanceEventDetail struct {
	maintenanceUpstreamEvent
	ContextSeries    []maintenanceBucket                    `json:"context_series"`
	IncidentSeries   []maintenanceBucket                    `json:"incident_series"`
	ComparisonSeries map[string]maintenanceComparisonSeries `json:"comparison_series"`
}

func newMaintenanceClient(baseURL *url.URL, apiKey string) *maintenanceClient {
	return &maintenanceClient{
		baseURL: baseURL,
		apiKey:  apiKey,
		client:  &http.Client{},
	}
}

func (c *maintenanceClient) LatestBatch(ctx context.Context) (*maintenanceBatch, error) {
	query := url.Values{}
	query.Set("allow_stale", "true")
	path := "/internal/v1/maintenance/batches/latest"
	var batch maintenanceBatch
	err := c.getJSON(ctx, path, query, &batch)
	var upstream *maintenanceUpstreamError
	if errors.As(err, &upstream) && upstream.Status == http.StatusNotFound {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &batch, nil
}

func (c *maintenanceClient) Batch(
	ctx context.Context,
	batchID string,
) (*maintenanceBatch, error) {
	path := "/internal/v1/maintenance/batches/" + url.PathEscape(batchID)
	var batch maintenanceBatch
	if err := c.getJSON(ctx, path, nil, &batch); err != nil {
		return nil, err
	}
	return &batch, nil
}

func (c *maintenanceClient) RunBatch(
	ctx context.Context,
	window maintenanceWindow,
) (*maintenanceBatch, error) {
	body := map[string]any{
		"window_start": window.Start.Format(time.RFC3339),
		"window_end":   window.End.Format(time.RFC3339),
		"data_cutoff":  window.End.Format(time.RFC3339),
		"force":        false,
	}
	var batch maintenanceBatch
	err := c.doJSON(
		ctx,
		http.MethodPost,
		"/internal/v1/maintenance/batches",
		nil,
		body,
		&batch,
	)
	var upstream *maintenanceUpstreamError
	if errors.As(err, &upstream) && batch.BatchID != "" {
		return &batch, err
	}
	if err != nil {
		return nil, err
	}
	return &batch, nil
}

func (c *maintenanceClient) ListEvents(
	ctx context.Context,
	batchID string,
) ([]maintenanceUpstreamEvent, error) {
	query := url.Values{}
	query.Set("batch_id", batchID)
	query.Set("include_handled", "true")
	query.Set("limit", "1000")
	var response maintenanceEventList
	if err := c.getJSON(ctx, "/internal/v1/maintenance/events", query, &response); err != nil {
		return nil, err
	}
	return response.Events, nil
}

func (c *maintenanceClient) Stations(ctx context.Context) ([]maintenanceStation, error) {
	var stations []maintenanceStation
	if err := c.getJSON(ctx, "/api/v1/stations", nil, &stations); err != nil {
		return nil, err
	}
	return stations, nil
}

func (c *maintenanceClient) EventDetail(
	ctx context.Context,
	eventID string,
) (*maintenanceEventDetail, error) {
	var detail maintenanceEventDetail
	path := "/internal/v1/maintenance/events/" + url.PathEscape(eventID)
	if err := c.getJSON(ctx, path, nil, &detail); err != nil {
		return nil, err
	}
	return &detail, nil
}

func (c *maintenanceClient) BatteryVoltage(
	ctx context.Context,
	siteID, equipmentID string,
	start, end time.Time,
) ([]maintenanceTimeSeriesPoint, error) {
	query := url.Values{}
	query.Set("metric", "battery_voltage")
	query.Set("device_id", equipmentID)
	query.Set("start", start.Format(time.RFC3339))
	query.Set("end", end.Format(time.RFC3339))
	query.Set("interval", strconv.Itoa(300))
	path := "/api/v1/stations/" + url.PathEscape(siteID) + "/telemetry"
	var response maintenanceTelemetryResponse
	if err := c.getJSON(ctx, path, query, &response); err != nil {
		return nil, err
	}
	points := make([]maintenanceTimeSeriesPoint, 0, len(response.Points))
	for _, point := range response.Points {
		points = append(points, maintenanceTimeSeriesPoint{
			Time:  point.Time,
			Value: point.Avg,
		})
	}
	return points, nil
}

func (c *maintenanceClient) getJSON(
	ctx context.Context,
	path string,
	query url.Values,
	target any,
) error {
	return c.doJSON(ctx, http.MethodGet, path, query, nil, target)
}

func (c *maintenanceClient) doJSON(
	ctx context.Context,
	method, path string,
	query url.Values,
	body, target any,
) error {
	targetURL := c.baseURL.JoinPath(strings.TrimPrefix(path, "/"))
	if query != nil {
		targetURL.RawQuery = query.Encode()
	}

	var reader io.Reader
	if body != nil {
		payload, err := json.Marshal(body)
		if err != nil {
			return fmt.Errorf("encode maintenance request: %w", err)
		}
		reader = bytes.NewReader(payload)
	}
	request, err := http.NewRequestWithContext(ctx, method, targetURL.String(), reader)
	if err != nil {
		return fmt.Errorf("create maintenance request: %w", err)
	}
	request.Header.Set("Accept", "application/json")
	request.Header.Set(requestIDHeader, newRequestID())
	if body != nil {
		request.Header.Set("Content-Type", "application/json; charset=utf-8")
	}
	if c.apiKey != "" {
		request.Header.Set("X-API-Key", c.apiKey)
	}

	response, err := c.client.Do(request)
	if err != nil {
		return fmt.Errorf("call maintenance service: %w", err)
	}
	defer response.Body.Close()

	payload, err := io.ReadAll(io.LimitReader(response.Body, maintenanceMaxResponseBytes))
	if err != nil {
		return fmt.Errorf("read maintenance response: %w", err)
	}
	if response.StatusCode < http.StatusOK || response.StatusCode >= http.StatusMultipleChoices {
		upstream := &maintenanceUpstreamError{
			Status:  response.StatusCode,
			Message: fmt.Sprintf("maintenance service returned HTTP %d", response.StatusCode),
		}
		var problem struct {
			Code    string          `json:"code"`
			Message string          `json:"message"`
			Detail  json.RawMessage `json:"detail"`
		}
		if json.Unmarshal(payload, &problem) == nil {
			upstream.Code = problem.Code
			if problem.Message != "" {
				upstream.Message = problem.Message
			} else if len(problem.Detail) > 0 {
				var detailMessage string
				if json.Unmarshal(problem.Detail, &detailMessage) == nil {
					upstream.Message = detailMessage
				}
			}
		}
		if target != nil && len(payload) > 0 {
			_ = json.Unmarshal(payload, target)
		}
		return upstream
	}
	if target == nil || len(payload) == 0 {
		return nil
	}
	if err := json.Unmarshal(payload, target); err != nil {
		return fmt.Errorf("decode maintenance response: %w", err)
	}
	return nil
}
