package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"time"
)

const maintenanceStateVersion = 1

var errMaintenanceEventNotFound = errors.New("maintenance event not found")

type maintenanceStateFile struct {
	Version    int                               `json:"version"`
	Revision   int64                             `json:"revision"`
	Scan       *maintenanceScan                  `json:"scan"`
	Batches    map[string]maintenanceBatchRecord `json:"batches"`
	WorkOrders map[string]maintenanceWorkOrder   `json:"workOrders"`
}

type maintenanceStore struct {
	mu         sync.RWMutex
	path       string
	revision   int64
	scan       *maintenanceScan
	batches    map[string]maintenanceBatchRecord
	workOrders map[string]maintenanceWorkOrder
}

func newMaintenanceStore(path string) (*maintenanceStore, error) {
	store := &maintenanceStore{
		path:       path,
		batches:    make(map[string]maintenanceBatchRecord),
		workOrders: make(map[string]maintenanceWorkOrder),
	}

	file, err := os.Open(path)
	if errors.Is(err, os.ErrNotExist) {
		return store, nil
	}
	if err != nil {
		return store, fmt.Errorf("open maintenance work-order store: %w", err)
	}
	defer file.Close()

	var state maintenanceStateFile
	if err := json.NewDecoder(file).Decode(&state); err != nil {
		return store, fmt.Errorf("decode maintenance work-order store: %w", err)
	}
	if state.Version != maintenanceStateVersion {
		return store, fmt.Errorf(
			"unsupported maintenance work-order store version %d", state.Version,
		)
	}
	store.revision = state.Revision
	store.scan = state.Scan
	if state.Batches != nil {
		store.batches = state.Batches
	}
	if state.WorkOrders != nil {
		store.workOrders = state.WorkOrders
	}
	return store, nil
}

func (s *maintenanceStore) List(status string) ([]maintenanceWorkOrder, maintenanceCounts) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	items := make([]maintenanceWorkOrder, 0, len(s.workOrders))
	counts := s.countsLocked()
	for _, item := range s.workOrders {
		if status == "" || item.Status == status {
			items = append(items, item)
		}
	}
	sort.Slice(items, func(i, j int) bool {
		return items[i].TriggeredAt.After(items[j].TriggeredAt)
	})
	return items, counts
}

func (s *maintenanceStore) Get(id string) (maintenanceWorkOrder, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	item, ok := s.workOrders[id]
	if !ok {
		return maintenanceWorkOrder{}, errMaintenanceEventNotFound
	}
	return item, nil
}

func (s *maintenanceStore) Snapshot() maintenanceSnapshot {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.snapshotLocked()
}

func (s *maintenanceStore) UpsertBatch(
	items []maintenanceWorkOrder,
) (maintenanceSnapshot, []maintenanceWorkOrder, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	created := make([]maintenanceWorkOrder, 0)
	changed := false
	for _, incoming := range items {
		if previous, ok := s.workOrders[incoming.ID]; ok {
			incoming.Status = previous.Status
			incoming.Review = previous.Review
		} else {
			incoming.Status = maintenanceStatusPending
			created = append(created, incoming)
		}
		s.workOrders[incoming.ID] = incoming
		changed = true
	}
	if changed {
		s.revision++
		if err := s.saveLocked(); err != nil {
			return maintenanceSnapshot{}, nil, err
		}
	}
	return s.snapshotLocked(), created, nil
}

func (s *maintenanceStore) SetScan(scan maintenanceScan) (maintenanceSnapshot, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	copy := scan
	s.scan = &copy
	if scan.BatchID != "" {
		processedAt := time.Now()
		if scan.FinishedAt != nil {
			processedAt = *scan.FinishedAt
		}
		s.batches[scan.BatchID] = maintenanceBatchRecord{
			BatchID:     scan.BatchID,
			Status:      scan.Status,
			StartedAt:   scan.StartedAt,
			FinishedAt:  scan.FinishedAt,
			Error:       scan.Error,
			Window:      scan.Window,
			EventCount:  scan.EventCount,
			ProcessedAt: processedAt,
		}
	}
	s.revision++
	if err := s.saveLocked(); err != nil {
		return maintenanceSnapshot{}, err
	}
	return s.snapshotLocked(), nil
}

func (s *maintenanceStore) BatchHistory() []maintenanceBatchRecord {
	s.mu.RLock()
	defer s.mu.RUnlock()
	items := make([]maintenanceBatchRecord, 0, len(s.batches))
	for _, item := range s.batches {
		items = append(items, item)
	}
	sort.Slice(items, func(i, j int) bool {
		return items[i].ProcessedAt.After(items[j].ProcessedAt)
	})
	return items
}

func (s *maintenanceStore) RecordBatch(
	record maintenanceBatchRecord,
) (maintenanceSnapshot, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if record.ProcessedAt.IsZero() {
		record.ProcessedAt = time.Now()
	}
	s.batches[record.BatchID] = record
	s.revision++
	if err := s.saveLocked(); err != nil {
		return maintenanceSnapshot{}, err
	}
	return s.snapshotLocked(), nil
}

func (s *maintenanceStore) Review(
	id, outcome, comment string,
	now time.Time,
) (maintenanceWorkOrder, maintenanceSnapshot, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	item, ok := s.workOrders[id]
	if !ok {
		return maintenanceWorkOrder{}, maintenanceSnapshot{}, errMaintenanceEventNotFound
	}
	reviewedAt := now
	var updatedAt *time.Time
	if item.Review != nil {
		reviewedAt = item.Review.ReviewedAt
		updatedAt = &now
	}
	item.Review = &maintenanceReview{
		Outcome:    outcome,
		Comment:    comment,
		ReviewedAt: reviewedAt,
		ReviewedBy: "本机用户",
		UpdatedAt:  updatedAt,
	}
	item.Status = maintenanceStatusConfirmed
	s.workOrders[id] = item
	s.revision++
	if err := s.saveLocked(); err != nil {
		return maintenanceWorkOrder{}, maintenanceSnapshot{}, err
	}
	return item, s.snapshotLocked(), nil
}

func (s *maintenanceStore) ActiveScan() *maintenanceScan {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.scan == nil {
		return nil
	}
	copy := *s.scan
	return &copy
}

func (s *maintenanceStore) countsLocked() maintenanceCounts {
	var counts maintenanceCounts
	for _, item := range s.workOrders {
		if item.Status == maintenanceStatusPending {
			counts.Pending++
		}
		if item.Status == maintenanceStatusConfirmed {
			counts.Confirmed++
		}
		switch item.HealthLevel {
		case maintenanceHealthWatch:
			counts.Watch++
		case maintenanceHealthInspect:
			counts.Inspect++
		case maintenanceHealthInsufficientData:
			counts.InsufficientData++
		}
	}
	return counts
}

func (s *maintenanceStore) snapshotLocked() maintenanceSnapshot {
	items := make([]maintenanceWorkOrder, 0, len(s.workOrders))
	for _, item := range s.workOrders {
		items = append(items, item)
	}
	sort.Slice(items, func(i, j int) bool {
		return items[i].TriggeredAt.After(items[j].TriggeredAt)
	})
	var scan *maintenanceScan
	if s.scan != nil {
		copy := *s.scan
		scan = &copy
	}
	return maintenanceSnapshot{
		Revision: s.revision,
		Scan:     scan,
		Items:    items,
		Counts:   s.countsLocked(),
	}
}

func (s *maintenanceStore) saveLocked() error {
	if s.path == "" {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(s.path), 0o755); err != nil {
		return fmt.Errorf("create maintenance data directory: %w", err)
	}

	state := maintenanceStateFile{
		Version:    maintenanceStateVersion,
		Revision:   s.revision,
		Scan:       s.scan,
		Batches:    s.batches,
		WorkOrders: s.workOrders,
	}
	file, err := os.CreateTemp(filepath.Dir(s.path), ".maintenance-*.json")
	if err != nil {
		return fmt.Errorf("create temporary maintenance store: %w", err)
	}
	tempPath := file.Name()
	defer os.Remove(tempPath)

	encoder := json.NewEncoder(file)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(state); err != nil {
		_ = file.Close()
		return fmt.Errorf("encode maintenance store: %w", err)
	}
	if err := file.Sync(); err != nil {
		_ = file.Close()
		return fmt.Errorf("sync maintenance store: %w", err)
	}
	if err := file.Close(); err != nil {
		return fmt.Errorf("close maintenance store: %w", err)
	}
	if err := os.Rename(tempPath, s.path); err != nil {
		return fmt.Errorf("replace maintenance store: %w", err)
	}
	return nil
}
