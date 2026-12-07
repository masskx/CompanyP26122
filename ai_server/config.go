package main

import (
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/url"
	"os"
	pathpkg "path"
	"strings"
	"time"
)

const (
	// 以下常量是 config.json 未填写对应字段时使用的默认值。
	defaultConfigPath            = "config.json"
	defaultAddr                  = "127.0.0.1:8080"
	defaultEnvironment           = "development"
	defaultLogLevel              = "info"
	defaultShutdownTimeout       = "10s"
	defaultComputeChatPath       = "/api/v1/chat"
	defaultComputeServiceTimeout = "3m"
	defaultMaintenanceTimeout    = "10m"
	defaultMaintenanceWorkOrders = "var/maintenance/work-orders.json"
	defaultMaintenanceScanTime   = "00:10"
	defaultMaintenanceTimezone   = "Asia/Shanghai"
	defaultMaintenanceStaleAfter = "26h"
)

// config 是配置加载、校验并完成类型转换后，服务运行时使用的配置。
type config struct {
	Addr                string            // HTTP 服务监听地址。
	Environment         string            // 运行环境；production 使用 JSON 格式日志。
	LogLevel            slog.Level        // 日志级别。
	ShutdownTimeout     time.Duration     // 收到退出信号后等待优雅关闭的最长时间。
	ComputeBaseURL      *url.URL          // 算力服基础地址，供维护模块使用。
	ComputeURL          *url.URL          // 算力服聊天接口的完整地址。
	ComputeAssistantURL *url.URL          // 算力服会话管理接口的基础地址。
	ComputeTimeout      time.Duration     // 调用算力服聊天及 SSE 流的总超时。
	ComputeAPIKey       string            // 调用算力服时使用的 API Key；为空则不发送。
	Maintenance         maintenanceConfig // 预测性维护模块的配置。
}

// fileConfig 对应 config.json 的顶层结构，保留字符串形式以便加载时统一校验。
type fileConfig struct {
	ListenAddr      string                `json:"listen_addr"`      // HTTP 监听地址，例如 127.0.0.1:8080。
	Environment     string                `json:"environment"`      // development 或 production。
	LogLevel        string                `json:"log_level"`        // debug、info、warn 或 error。
	ShutdownTimeout string                `json:"shutdown_timeout"` // Go duration 格式，例如 10s。
	Compute         computeFileConfig     `json:"compute"`          // 算力服连接配置。
	Maintenance     maintenanceFileConfig `json:"maintenance"`      // 预测性维护配置。
}

// computeFileConfig 对应 config.json 中的 compute 节点。
type computeFileConfig struct {
	BaseURL       string `json:"base_url"`       // 算力服基础地址，必须使用 http 或 https。
	ChatPath      string `json:"chat_path"`      // 聊天接口路径，默认 /api/v1/chat。
	AssistantPath string `json:"assistant_path"` // 会话管理接口基础路径，默认取聊天路径的父路径。
	Timeout       string `json:"timeout"`        // 请求总超时，默认 3m。
	APIKey        string `json:"api_key"`        // 发给算力服的可选 API Key。
}

// maintenanceConfig 是预测性维护模块完成校验后的运行时配置。
type maintenanceConfig struct {
	WorkOrdersFile string                     // 本地工单持久化文件。
	RequestTimeout time.Duration              // 单次维护批次或详情请求超时。
	ImportBatchIDs []string                   // 启动时导入的历史批次。
	Scheduler      maintenanceSchedulerConfig // 定时扫描设置。
}

// maintenanceSchedulerConfig 是定时扫描完成解析后的运行时配置。
type maintenanceSchedulerConfig struct {
	Enabled    bool           // 是否启用定时扫描。
	ScanTime   string         // 每日扫描时间，格式为 HH:MM。
	Timezone   *time.Location // 解析后的扫描时区。
	StaleAfter time.Duration  // 判断扫描结果是否过期的阈值。
}

// maintenanceFileConfig 对应 config.json 中的 maintenance 节点。
type maintenanceFileConfig struct {
	WorkOrdersFile string                         `json:"work_orders_file"` // 本地工单文件。
	RequestTimeout string                         `json:"request_timeout"`  // 单次请求超时。
	ImportBatchIDs []string                       `json:"import_batch_ids"` // 历史批次导入。
	Scheduler      maintenanceSchedulerFileConfig `json:"scheduler"`        // 定时扫描配置。
}

// maintenanceSchedulerFileConfig 对应 config.json 中的 maintenance.scheduler 节点。
type maintenanceSchedulerFileConfig struct {
	Enabled    bool   `json:"enabled"`     // 是否启用定时扫描。
	ScanTime   string `json:"scan_time"`   // 扫描时间，格式为 HH:MM。
	Timezone   string `json:"timezone"`    // IANA 时区名称，例如 Asia/Shanghai。
	StaleAfter string `json:"stale_after"` // Go duration 格式，例如 26h。
}

// loadConfig 读取并校验一个 JSON 配置文件，同时补齐默认值。
func loadConfig(path string) (config, error) {
	file, err := os.Open(path)
	if err != nil {
		return config{}, fmt.Errorf("open config %q: %w", path, err)
	}
	defer file.Close()

	raw := fileConfig{
		ListenAddr:      defaultAddr,
		Environment:     defaultEnvironment,
		LogLevel:        defaultLogLevel,
		ShutdownTimeout: defaultShutdownTimeout,
		Compute: computeFileConfig{
			ChatPath: defaultComputeChatPath,
			Timeout:  defaultComputeServiceTimeout,
		},
		Maintenance: maintenanceFileConfig{
			WorkOrdersFile: defaultMaintenanceWorkOrders,
			RequestTimeout: defaultMaintenanceTimeout,
			Scheduler: maintenanceSchedulerFileConfig{
				Enabled:    false,
				ScanTime:   defaultMaintenanceScanTime,
				Timezone:   defaultMaintenanceTimezone,
				StaleAfter: defaultMaintenanceStaleAfter,
			},
		},
	}

	decoder := json.NewDecoder(file)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&raw); err != nil {
		return config{}, fmt.Errorf("decode config %q: %w", path, err)
	}
	if err := decoder.Decode(&struct{}{}); err != io.EOF {
		return config{}, fmt.Errorf("config %q must contain one JSON object", path)
	}

	listenAddr := strings.TrimSpace(raw.ListenAddr)
	if listenAddr == "" {
		listenAddr = defaultAddr
	}

	environment := strings.ToLower(strings.TrimSpace(raw.Environment))
	if environment == "" {
		environment = defaultEnvironment
	}

	levelText := strings.TrimSpace(raw.LogLevel)
	if levelText == "" {
		levelText = defaultLogLevel
	}
	var level slog.Level
	if err := level.UnmarshalText([]byte(levelText)); err != nil {
		return config{}, fmt.Errorf(
			"log_level %q must be one of debug, info, warn, error: %w",
			levelText,
			err,
		)
	}

	shutdownTimeout, err := parseConfigDuration(
		"shutdown_timeout",
		raw.ShutdownTimeout,
		defaultShutdownTimeout,
	)
	if err != nil {
		return config{}, err
	}

	baseURL, err := parseComputeBaseURL(raw.Compute.BaseURL)
	if err != nil {
		return config{}, err
	}
	chatPath, err := parseComputeChatPath(raw.Compute.ChatPath)
	if err != nil {
		return config{}, err
	}
	assistantPath := strings.TrimSpace(raw.Compute.AssistantPath)
	if assistantPath == "" {
		assistantPath = pathpkg.Dir(chatPath)
	}
	assistantPath, err = parseComputePath("compute.assistant_path", assistantPath)
	if err != nil {
		return config{}, err
	}
	computeTimeout, err := parseConfigDuration(
		"compute.timeout",
		raw.Compute.Timeout,
		defaultComputeServiceTimeout,
	)
	if err != nil {
		return config{}, err
	}

	maintenance, err := parseMaintenanceConfig(raw.Maintenance)
	if err != nil {
		return config{}, err
	}

	return config{
		Addr:                listenAddr,
		Environment:         environment,
		LogLevel:            level,
		ShutdownTimeout:     shutdownTimeout,
		ComputeBaseURL:      baseURL,
		ComputeURL:          baseURL.JoinPath(strings.TrimPrefix(chatPath, "/")),
		ComputeAssistantURL: baseURL.JoinPath(strings.TrimPrefix(assistantPath, "/")),
		ComputeTimeout:      computeTimeout,
		ComputeAPIKey:       strings.TrimSpace(raw.Compute.APIKey),
		Maintenance:         maintenance,
	}, nil
}

func parseMaintenanceConfig(raw maintenanceFileConfig) (maintenanceConfig, error) {
	workOrdersFile := strings.TrimSpace(raw.WorkOrdersFile)
	if workOrdersFile == "" {
		workOrdersFile = defaultMaintenanceWorkOrders
	}
	requestTimeout, err := parseConfigDuration(
		"maintenance.request_timeout",
		raw.RequestTimeout,
		defaultMaintenanceTimeout,
	)
	if err != nil {
		return maintenanceConfig{}, err
	}
	importBatchIDs := make([]string, 0, len(raw.ImportBatchIDs))
	seenImportIDs := make(map[string]struct{}, len(raw.ImportBatchIDs))
	for _, value := range raw.ImportBatchIDs {
		id := strings.TrimSpace(value)
		if id == "" {
			return maintenanceConfig{}, fmt.Errorf(
				"maintenance.import_batch_ids must not contain empty values",
			)
		}
		if len(id) > 128 {
			return maintenanceConfig{}, fmt.Errorf(
				"maintenance.import_batch_ids value %q must not exceed 128 characters",
				id,
			)
		}
		if _, exists := seenImportIDs[id]; exists {
			continue
		}
		seenImportIDs[id] = struct{}{}
		importBatchIDs = append(importBatchIDs, id)
	}

	scanTime := strings.TrimSpace(raw.Scheduler.ScanTime)
	if scanTime == "" {
		scanTime = defaultMaintenanceScanTime
	}
	if _, err := time.Parse("15:04", scanTime); err != nil {
		return maintenanceConfig{}, fmt.Errorf(
			"maintenance.scheduler.scan_time %q must use HH:MM: %w",
			scanTime,
			err,
		)
	}

	timezone := strings.TrimSpace(raw.Scheduler.Timezone)
	if timezone == "" {
		timezone = defaultMaintenanceTimezone
	}
	location, err := time.LoadLocation(timezone)
	if err != nil {
		return maintenanceConfig{}, fmt.Errorf(
			"maintenance.scheduler.timezone %q is invalid: %w",
			timezone,
			err,
		)
	}

	staleAfter, err := parseConfigDuration(
		"maintenance.scheduler.stale_after",
		raw.Scheduler.StaleAfter,
		defaultMaintenanceStaleAfter,
	)
	if err != nil {
		return maintenanceConfig{}, err
	}

	return maintenanceConfig{
		WorkOrdersFile: workOrdersFile,
		RequestTimeout: requestTimeout,
		ImportBatchIDs: importBatchIDs,
		Scheduler: maintenanceSchedulerConfig{
			Enabled:    raw.Scheduler.Enabled,
			ScanTime:   scanTime,
			Timezone:   location,
			StaleAfter: staleAfter,
		},
	}, nil
}

func parseConfigDuration(field, value, fallback string) (time.Duration, error) {
	text := strings.TrimSpace(value)
	if text == "" {
		text = fallback
	}
	duration, err := time.ParseDuration(text)
	if err != nil {
		return 0, fmt.Errorf("%s %q must be a valid duration: %w", field, text, err)
	}
	if duration <= 0 {
		return 0, fmt.Errorf("%s %q must be greater than zero", field, text)
	}
	return duration, nil
}

func parseComputeBaseURL(value string) (*url.URL, error) {
	text := strings.TrimSpace(value)
	if text == "" {
		return nil, fmt.Errorf("compute.base_url must be provided")
	}

	parsed, err := url.Parse(text)
	if err != nil {
		return nil, fmt.Errorf("compute.base_url %q is not a valid URL: %w", text, err)
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return nil, fmt.Errorf("compute.base_url %q must use http or https", text)
	}
	if parsed.Host == "" {
		return nil, fmt.Errorf("compute.base_url %q must include a host", text)
	}
	if parsed.User != nil {
		return nil, fmt.Errorf("compute.base_url %q must not include user information", text)
	}
	if parsed.RawQuery != "" || parsed.Fragment != "" {
		return nil, fmt.Errorf("compute.base_url %q must not include a query or fragment", text)
	}
	parsed.Path = strings.TrimRight(parsed.Path, "/")
	return parsed, nil
}

func parseComputeChatPath(value string) (string, error) {
	return parseComputePath("compute.chat_path", value)
}

func parseComputePath(field, value string) (string, error) {
	text := strings.TrimSpace(value)
	if text == "" && field == "compute.chat_path" {
		text = defaultComputeChatPath
	}
	if text == "" {
		return "", fmt.Errorf("%s must be provided", field)
	}
	if !strings.HasPrefix(text, "/") {
		return "", fmt.Errorf("%s %q must start with /", field, text)
	}
	if strings.ContainsAny(text, "?#") {
		return "", fmt.Errorf("%s %q must not include a query or fragment", field, text)
	}

	parsed, err := url.ParseRequestURI(text)
	if err != nil {
		return "", fmt.Errorf("%s %q is not a valid request path: %w", field, text, err)
	}
	if parsed.IsAbs() || parsed.Host != "" || parsed.RawQuery != "" || parsed.Fragment != "" {
		return "", fmt.Errorf("%s %q must be a path without host, query, or fragment", field, text)
	}
	return text, nil
}
