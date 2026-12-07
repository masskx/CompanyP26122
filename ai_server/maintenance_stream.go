package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"sync"
	"time"
)

const maintenanceStreamHeartbeat = 15 * time.Second

type maintenanceEventStreamPayload struct {
	Event  maintenanceWorkOrder `json:"event"`
	Counts maintenanceCounts    `json:"counts"`
}

type maintenanceStreamMessage struct {
	Event    string
	Revision int64
	Data     any
}

type maintenanceEventHub struct {
	mu      sync.Mutex
	closed  bool
	clients map[chan maintenanceStreamMessage]struct{}
}

func newMaintenanceEventHub() *maintenanceEventHub {
	return &maintenanceEventHub{
		clients: make(map[chan maintenanceStreamMessage]struct{}),
	}
}

func (h *maintenanceEventHub) subscribe() (
	chan maintenanceStreamMessage,
	func(),
) {
	channel := make(chan maintenanceStreamMessage, 32)
	h.mu.Lock()
	if h.closed {
		close(channel)
		h.mu.Unlock()
		return channel, func() {}
	}
	h.clients[channel] = struct{}{}
	h.mu.Unlock()

	unsubscribe := func() {
		h.mu.Lock()
		defer h.mu.Unlock()
		if _, ok := h.clients[channel]; ok {
			delete(h.clients, channel)
			close(channel)
		}
	}
	return channel, unsubscribe
}

func (h *maintenanceEventHub) publish(message maintenanceStreamMessage) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed {
		return
	}
	for channel := range h.clients {
		select {
		case channel <- message:
		default:
			delete(h.clients, channel)
			close(channel)
		}
	}
}

func (h *maintenanceEventHub) close() {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed {
		return
	}
	h.closed = true
	for channel := range h.clients {
		delete(h.clients, channel)
		close(channel)
	}
}

func (s *server) handleMaintenanceEventStream(
	w http.ResponseWriter,
	r *http.Request,
) {
	channel, unsubscribe := s.maintenance.hub.subscribe()
	defer unsubscribe()

	controller := http.NewResponseController(w)
	if err := controller.SetWriteDeadline(time.Time{}); err != nil {
		s.logger.Debug("could not clear maintenance stream write deadline", "error", err)
	}

	w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")
	w.WriteHeader(http.StatusOK)

	snapshot := s.maintenance.store.Snapshot()
	if err := writeMaintenanceSSE(
		w, controller, "snapshot", snapshot.Revision, snapshot,
	); err != nil {
		return
	}

	heartbeat := time.NewTicker(maintenanceStreamHeartbeat)
	defer heartbeat.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case <-heartbeat.C:
			if _, err := fmt.Fprint(w, ": ping\n\n"); err != nil {
				return
			}
			if err := controller.Flush(); err != nil {
				return
			}
		case message, ok := <-channel:
			if !ok {
				return
			}
			if err := writeMaintenanceSSE(
				w, controller, message.Event, message.Revision, message.Data,
			); err != nil {
				return
			}
		}
	}
}

func writeMaintenanceSSE(
	w http.ResponseWriter,
	controller *http.ResponseController,
	event string,
	revision int64,
	data any,
) error {
	payload, err := json.Marshal(data)
	if err != nil {
		return err
	}
	if _, err := fmt.Fprintf(
		w, "id: %d\nevent: %s\ndata: %s\n\n", revision, event, payload,
	); err != nil {
		return err
	}
	return controller.Flush()
}
