package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	maintenanceStatusPending   = "pending"
	maintenanceStatusConfirmed = "confirmed"

	maintenanceHealthWatch            = "watch"
	maintenanceHealthInspect          = "inspect"
	maintenanceHealthInsufficientData = "insufficient_data"

	maintenanceScanRunning = "running"
	maintenanceScanReady   = "ready"
	maintenanceScanPartial = "partial"
	maintenanceScanFailed  = "failed"
)

type maintenanceCounts struct {
	Pending          int `json:"pending"`
	Confirmed        int `json:"confirmed"`
	Watch            int `json:"watch"`
	Inspect          int `json:"inspect"`
	InsufficientData int `json:"insufficient_data"`
}

type maintenanceSnapshot struct {
	Revision int64                  `json:"revision"`
	Scan     *maintenanceScan       `json:"scan"`
	Items    []maintenanceWorkOrder `json:"items"`
	Counts   maintenanceCounts      `json:"counts"`
}

type maintenanceEventListResponse struct {
	Items  []maintenanceWorkOrder `json:"items"`
	Counts maintenanceCounts      `json:"counts"`
}

type maintenanceScanResponse struct {
	Scan *maintenanceScan `json:"scan"`
}

type maintenanceScanTriggerResponse struct {
	Started bool             `json:"started"`
	Scan    *maintenanceScan `json:"scan"`
}

type maintenanceBatchHistoryResponse struct {
	Items []maintenanceBatchRecord `json:"items"`
}

type maintenanceWindow struct {
	Start time.Time `json:"start"`
	End   time.Time `json:"end"`
}

type maintenanceScan struct {
	BatchID    string             `json:"batchId"`
	Status     string             `json:"status"`
	StartedAt  time.Time          `json:"startedAt"`
	FinishedAt *time.Time         `json:"finishedAt"`
	Error      *string            `json:"error"`
	IsStale    bool               `json:"isStale"`
	Window     *maintenanceWindow `json:"window,omitempty"`
	EventCount int                `json:"eventCount"`
}

type maintenanceBatchRecord struct {
	BatchID     string             `json:"batchId"`
	Status      string             `json:"status"`
	StartedAt   time.Time          `json:"startedAt"`
	FinishedAt  *time.Time         `json:"finishedAt"`
	Error       *string            `json:"error"`
	Window      *maintenanceWindow `json:"window,omitempty"`
	EventCount  int                `json:"eventCount"`
	ProcessedAt time.Time          `json:"processedAt"`
}

type maintenanceWorkOrder struct {
	ID               string                    `json:"id"`
	BatchID          string                    `json:"batchId"`
	EventCode        string                    `json:"eventCode"`
	TriggeredAt      time.Time                 `json:"triggeredAt"`
	EndedAt          time.Time                 `json:"endedAt"`
	DurationSeconds  int                       `json:"durationSeconds"`
	SiteID           string                    `json:"siteId"`
	SiteName         string                    `json:"siteName"`
	EquipmentID      string                    `json:"equipmentId"`
	EquipmentName    string                    `json:"equipmentName"`
	EventTitle       string                    `json:"eventTitle"`
	EventSource      string                    `json:"eventSource"`
	RiskType         string                    `json:"riskType"`
	EquipmentType    string                    `json:"equipmentType"`
	HealthLevel      string                    `json:"healthLevel"`
	Status           string                    `json:"status"`
	OpenAtStart      bool                      `json:"openAtStart"`
	OpenAtEnd        bool                      `json:"openAtEnd"`
	AIAnalysis       maintenanceAnalysis       `json:"aiAnalysis"`
	Review           *maintenanceReview        `json:"review,omitempty"`
	Comparisons      json.RawMessage           `json:"comparisons,omitempty"`
	VoltageTrend     json.RawMessage           `json:"voltageTrend,omitempty"`
	BatteryJudgement json.RawMessage           `json:"batteryJudgement,omitempty"`
	DetectorTrend    *maintenanceDetectorTrend `json:"detectorTrend,omitempty"`
	BackupTrend      *maintenanceBackupTrend   `json:"backupTrend,omitempty"`
}

type maintenanceAnalysis struct {
	Summary           string                  `json:"summary"`
	Explanation       string                  `json:"explanation"`
	ExplanationSource string                  `json:"explanationSource"`
	Findings          []maintenanceFinding    `json:"findings"`
	Actions           []maintenanceAction     `json:"actions"`
	Limitations       []maintenanceLimitation `json:"limitations"`
}

type maintenanceFinding struct {
	RuleID        string   `json:"ruleId"`
	Code          string   `json:"code"`
	Severity      string   `json:"severity"`
	Metric        string   `json:"metric"`
	Observed      *float64 `json:"observed"`
	Baseline      *float64 `json:"baseline"`
	ChangePercent *float64 `json:"changePercent"`
	Window        string   `json:"window"`
	Message       string   `json:"message"`
	SourceRefs    []string `json:"sourceRefs"`
}

type maintenanceAction struct {
	ActionCode                string `json:"actionCode"`
	Priority                  string `json:"priority"`
	Text                      string `json:"text"`
	RequiresHumanConfirmation bool   `json:"requiresHumanConfirmation"`
}

type maintenanceLimitation struct {
	Code    string `json:"code"`
	Text    string `json:"text"`
	Affects string `json:"affects"`
}

type maintenanceReview struct {
	Outcome    string     `json:"outcome"`
	Comment    string     `json:"comment"`
	ReviewedAt time.Time  `json:"reviewedAt"`
	ReviewedBy string     `json:"reviewedBy"`
	UpdatedAt  *time.Time `json:"updatedAt,omitempty"`
}

type maintenanceReviewRequest struct {
	Outcome string `json:"outcome"`
	Comment string `json:"comment"`
}

type maintenanceTimeSeriesPoint struct {
	Time  time.Time `json:"time"`
	Value *float64  `json:"value"`
}

type maintenanceDetectorPeriod struct {
	DoseRate []maintenanceTimeSeriesPoint `json:"doseRate"`
	Incident []maintenanceTimeSeriesPoint `json:"incident"`
}

type maintenanceDetectorTrend struct {
	Current24h maintenanceDetectorPeriod `json:"current24h"`
	LastMonth  maintenanceDetectorPeriod `json:"lastMonth"`
	LastYear   maintenanceDetectorPeriod `json:"lastYear"`
}

type maintenanceVoltageStats struct {
	Start   time.Time                    `json:"start"`
	End     time.Time                    `json:"end"`
	Mean    *float64                     `json:"mean"`
	Min     *float64                     `json:"min"`
	Max     *float64                     `json:"max"`
	First   *float64                     `json:"first"`
	Last    *float64                     `json:"last"`
	Change  *float64                     `json:"change"`
	PerHour *float64                     `json:"perHour"`
	Points  []maintenanceTimeSeriesPoint `json:"points"`
}

type maintenanceBackupTrend struct {
	Current   maintenanceVoltageStats `json:"current"`
	LastMonth maintenanceVoltageStats `json:"lastMonth"`
	LastYear  maintenanceVoltageStats `json:"lastYear"`
}

func (s *server) registerMaintenanceRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/maintenance/events", s.handleMaintenanceEvents)
	mux.HandleFunc(
		"GET /api/v1/maintenance/events/stream",
		s.handleMaintenanceEventStream,
	)
	mux.HandleFunc("GET /api/v1/maintenance/events/{id}", s.handleMaintenanceEvent)
	mux.HandleFunc(
		"PUT /api/v1/maintenance/events/{id}/review",
		s.handleMaintenanceReview,
	)
	mux.HandleFunc(
		"/api/v1/maintenance/events/{id}/review",
		methodNotAllowed("PUT"),
	)
	mux.HandleFunc("POST /api/v1/maintenance/scans", s.handleMaintenanceScanTrigger)
	mux.HandleFunc("GET /api/v1/maintenance/scans", s.handleMaintenanceScanHistory)
	mux.HandleFunc(
		"/api/v1/maintenance/scans",
		methodNotAllowed("GET, POST"),
	)
	mux.HandleFunc(
		"GET /api/v1/maintenance/scan-status/latest",
		s.handleMaintenanceScanStatus,
	)
}

func (s *server) handleMaintenanceEvents(w http.ResponseWriter, r *http.Request) {
	status := strings.TrimSpace(r.URL.Query().Get("status"))
	if status != "" && status != maintenanceStatusPending &&
		status != maintenanceStatusConfirmed {
		writeJSON(w, http.StatusUnprocessableEntity, errorResponse{
			Code:      "invalid_maintenance_status",
			Message:   "status must be pending or confirmed",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}

	items, counts := s.maintenance.store.List(status)
	writeJSON(w, http.StatusOK, maintenanceEventListResponse{
		Items:  items,
		Counts: counts,
	})
}

func (s *server) handleMaintenanceEvent(w http.ResponseWriter, r *http.Request) {
	event, err := s.maintenance.EventDetail(
		r.Context(), strings.TrimSpace(r.PathValue("id")),
	)
	if errors.Is(err, errMaintenanceEventNotFound) {
		writeJSON(w, http.StatusNotFound, errorResponse{
			Code:      "maintenance_event_not_found",
			Message:   "maintenance event not found",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusBadGateway, errorResponse{
			Code:      "maintenance_detail_unavailable",
			Message:   "maintenance event detail is unavailable",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	writeJSON(w, http.StatusOK, event)
}

func (s *server) handleMaintenanceReview(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 8192)
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()

	var body maintenanceReviewRequest
	if err := decoder.Decode(&body); err != nil {
		writeMaintenanceValidationError(w, r, "invalid review request")
		return
	}
	if err := decoder.Decode(&struct{}{}); err != io.EOF {
		writeMaintenanceValidationError(w, r, "review request must contain one JSON object")
		return
	}

	body.Outcome = strings.TrimSpace(body.Outcome)
	body.Comment = strings.TrimSpace(body.Comment)
	if body.Outcome != "accurate" && body.Outcome != "needs_revision" {
		writeMaintenanceValidationError(w, r, "outcome must be accurate or needs_revision")
		return
	}
	if utf8.RuneCountInString(body.Comment) > 500 {
		writeMaintenanceValidationError(w, r, "comment must not exceed 500 characters")
		return
	}

	event, snapshot, err := s.maintenance.store.Review(
		strings.TrimSpace(r.PathValue("id")),
		body.Outcome,
		body.Comment,
		time.Now(),
	)
	if errors.Is(err, errMaintenanceEventNotFound) {
		writeJSON(w, http.StatusNotFound, errorResponse{
			Code:      "maintenance_event_not_found",
			Message:   "maintenance event not found",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, errorResponse{
			Code:      "maintenance_store_failed",
			Message:   "could not save the maintenance review",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	s.maintenance.publishSnapshot(snapshot)
	s.maintenance.publishEvent(event)
	writeJSON(w, http.StatusOK, event)
}

func (s *server) handleMaintenanceScanStatus(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, maintenanceScanResponse{
		Scan: s.maintenance.store.ActiveScan(),
	})
}

func (s *server) handleMaintenanceScanHistory(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, maintenanceBatchHistoryResponse{
		Items: s.maintenance.store.BatchHistory(),
	})
}

func (s *server) handleMaintenanceScanTrigger(w http.ResponseWriter, r *http.Request) {
	scan, started, err := s.maintenance.Trigger(r.Context())
	if errors.Is(err, errMaintenanceScanRunning) {
		writeJSON(w, http.StatusConflict, errorResponse{
			Code:      "maintenance_scan_running",
			Message:   "a maintenance scan is already running",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, errorResponse{
			Code:      "maintenance_scan_failed",
			Message:   "could not start the maintenance scan",
			RequestID: requestIDFromContext(r.Context()),
		})
		return
	}
	status := http.StatusOK
	if started {
		status = http.StatusAccepted
	}
	writeJSON(w, status, maintenanceScanTriggerResponse{
		Started: started,
		Scan:    scan,
	})
}

func writeMaintenanceValidationError(
	w http.ResponseWriter,
	r *http.Request,
	message string,
) {
	writeJSON(w, http.StatusUnprocessableEntity, errorResponse{
		Code:      "invalid_maintenance_review",
		Message:   message,
		RequestID: requestIDFromContext(r.Context()),
	})
}
