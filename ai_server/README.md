# ai_server

`ai_server` 是独立的 Go HTTP 服务，为前端提供健康检查、服务信息、小助手代理和
预测性维护事件。维护模块定时调用 FastAPI、生成并持久化本地工单，再通过 SSE
把事件增量推送给前端。它不连接 MQTT 或业务数据库，也不提供前端静态文件。

## 环境要求

- Go 1.22 或更高版本
- 仅使用 Go 标准库

## 配置

服务只从运行时 JSON 文件读取配置，不读取环境变量或 `.env`。

首次运行复制示例：

```powershell
cd ai_server
Copy-Item config.example.json config.json
```

以后每次只编辑本地 `config.json`，不要覆盖现场配置。示例内容：

```json
{
  "listen_addr": "127.0.0.1:8080",
  "environment": "development",
  "log_level": "info",
  "shutdown_timeout": "10s",
  "compute": {
    "base_url": "http://172.30.15.194:8000",
    "chat_path": "/api/v1/chat",
    "assistant_path": "/api/v1",
    "timeout": "3m",
    "api_key": ""
  },
  "maintenance": {
    "work_orders_file": "var/maintenance/work-orders.json",
    "request_timeout": "10m",
    "import_batch_ids": [],
    "scheduler": {
      "enabled": true,
      "scan_time": "00:10",
      "timezone": "Asia/Shanghai",
      "stale_after": "26h"
    }
  }
}
```

| 字段 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `listen_addr` | 否 | `127.0.0.1:8080` | HTTP 监听地址 |
| `environment` | 否 | `development` | `production` 使用 JSON 日志 |
| `log_level` | 否 | `info` | `debug`、`info`、`warn`、`error` |
| `shutdown_timeout` | 否 | `10s` | 优雅关闭超时 |
| `compute.base_url` | 是 | 无 | 算力服 FastAPI 基础地址 |
| `compute.chat_path` | 否 | `/api/v1/chat` | 算力服聊天接口路径 |
| `compute.assistant_path` | 否 | 由 `chat_path` 的父路径推导 | 算力服会话管理接口基础路径 |
| `compute.timeout` | 否 | `3m` | 单次聊天和 SSE 总超时 |
| `compute.api_key` | 否 | 空 | 发给算力服的 `X-API-Key`；为空时不发送 |
| `maintenance.work_orders_file` | 否 | `var/maintenance/work-orders.json` | 本地工单及审核状态持久化文件 |
| `maintenance.request_timeout` | 否 | `10m` | 单次维护批次、详情和曲线请求超时 |
| `maintenance.import_batch_ids` | 否 | 空 | 启动时按 ID 导入的 FastAPI 历史批次；导入幂等且不改写当前扫描状态 |
| `maintenance.scheduler.enabled` | 否 | `false` | 是否启动每日定时分析 |
| `maintenance.scheduler.scan_time` | 否 | `00:10` | 扫描时间，格式 `HH:MM` |
| `maintenance.scheduler.timezone` | 否 | `Asia/Shanghai` | 扫描时区 |
| `maintenance.scheduler.stale_after` | 否 | `26h` | 扫描结果过期判断阈值 |

未知 JSON 字段、非法 URL、非法路径、非法超时和非法日志级别都会使服务启动失败。
配置变化后重启服务，不支持热加载。

`config.json` 被视为本地实例配置，不提交到 Git；`config.example.json` 可以提交。

## 启动

```powershell
cd ai_server
go run . -config .\config.json
```

也可以显式指定其他配置文件：

```powershell
go run . -config D:\mes-config\ai-server.json
```

默认监听 `http://127.0.0.1:8080`。

## 本地联调 B

FastAPI 位于另一台电脑时，配置示例：

```json
{
  "listen_addr": "127.0.0.1:8080",
  "environment": "development",
  "log_level": "debug",
  "shutdown_timeout": "10s",
  "compute": {
    "base_url": "http://172.30.15.194:8000",
    "chat_path": "/api/v1/chat",
    "assistant_path": "/api/v1",
    "timeout": "3m",
    "api_key": ""
  }
}
```

B 必须监听局域网地址，例如：

```bash
cd backend
python scripts/run.py --host 0.0.0.0 --port 8000
```

并允许本机 IP 访问 B 的 TCP `8000`。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | 进程存活检查 |
| `GET` | `/readyz` | 服务就绪检查 |
| `GET` | `/api/v1/system/info` | 服务名称、版本、环境和当前时间 |
| `POST` | `/api/v1/assistant/chat` | 代理算力服聊天 SSE |
| `GET` | `/api/v1/assistant/sessions` | 查询会话列表 |
| `POST` | `/api/v1/assistant/sessions` | 创建会话 |
| `GET` | `/api/v1/assistant/sessions/{id}` | 查询会话详情 |
| `PATCH` | `/api/v1/assistant/sessions/{id}` | 重命名会话 |
| `DELETE` | `/api/v1/assistant/sessions/{id}` | 删除会话 |
| `GET` | `/api/v1/assistant/sessions/{id}/messages` | 查询历史消息 |
| `GET` | `/api/v1/maintenance/events` | 查询维护事件，可用 `status=pending\|confirmed` 筛选 |
| `GET` | `/api/v1/maintenance/events/{id}` | 查询维护事件详情 |
| `GET` | `/api/v1/maintenance/events/stream` | 维护事件和扫描状态 SSE |
| `PUT` | `/api/v1/maintenance/events/{id}/review` | 提交或修改人工审核 |
| `GET` | `/api/v1/maintenance/scan-status/latest` | 查询最新扫描状态 |
| `POST` | `/api/v1/maintenance/scans` | 立即检查并分析最近一个完整自然日 |
| `GET` | `/api/v1/maintenance/scans` | 查询 Go 已处理的批次历史 |

除聊天和维护 SSE 外，响应均为 JSON。所有响应都会返回 `X-Request-ID`。

维护分析只处理上一自然日的 24 小时窗口。启动检查、每日定时和手动触发使用同一套
新鲜度判断；批次窗口匹配且状态为 `ready/partial` 时直接读取，不重复调用 FastAPI。
事件按 `event_id` 一事件一工单保存，重复批次保留本地人工审核状态。
每次处理过的批次窗口、状态、事件数和完成时间也会持久化。最新批次没有事件时只更新
扫描状态，不删除此前保存的待处理或已确认工单。

聊天请求体：

```json
{"message":"你好","session_id":"可选，继续已有会话时填写"}
```

响应类型为 `text/event-stream`，事件包括 `session`、`stage`、`tool`、`result`、
`delta`、`citation`、`done` 和 `error`。前端本期仅处理会话、工具、回答增量、引用、
完成和错误事件。

会话管理请求由 Go 代理到 `compute.assistant_path` 下的对应接口。聊天和会话管理请求不会
向算力服转发 `X-User-Id`、`X-User-Roles` 或 `X-Client-Id`，算力服统一使用全局
`anonymous` 会话空间。`compute.api_key` 非空时继续作为服务级 `X-API-Key` 发送。

```powershell
Invoke-RestMethod http://127.0.0.1:8080/healthz
Invoke-RestMethod http://127.0.0.1:8080/readyz
Invoke-RestMethod http://127.0.0.1:8080/api/v1/system/info
```

## 测试

```powershell
go test ./...
go vet ./...
```

## 快速部署到主力服务器

主力服务器是 Linux x86_64，生产目录、服务和端口如下：

```text
服务器：172.16.103.16
目录：  /home/user/ai_server
程序：  /home/user/ai_server/ai-server
服务：  ai-server.service
端口：  8081
```

修改 `.go` 源码后，在 Windows 开发机执行以下三步。只上传 Linux/amd64
二进制，不上传 `.go` 源码，也不要让上传过程覆盖生产配置。

### 1. 编译

```powershell
cd D:\project\SWFH-26-122Agent\ai_server
go test ./...

$env:GOOS = "linux"
$env:GOARCH = "amd64"
$env:CGO_ENABLED = "0"
go build -trimpath -ldflags="-s -w" -o .\bin\ai-server-linux-amd64 .
Remove-Item Env:GOOS, Env:GOARCH, Env:CGO_ENABLED
```

### 2. 用 SCP 上传

先上传成临时文件，避免直接覆盖正在运行的程序：

```powershell
scp .\bin\ai-server-linux-amd64 user@172.16.103.16:/home/user/ai_server/ai-server.new
```

### 3. 备份、切换并重启

```powershell
ssh user@172.16.103.16 "cp /home/user/ai_server/ai-server /home/user/ai_server/ai-server.bak && chmod +x /home/user/ai_server/ai-server.new && mv /home/user/ai_server/ai-server.new /home/user/ai_server/ai-server && sudo systemctl restart ai-server"
```

验证：

```powershell
Invoke-RestMethod http://172.16.103.16:8081/healthz
Invoke-RestMethod http://172.16.103.16:8081/api/v1/system/info
```

`/api/v1/system/info` 返回的 `name` 应为 `ai-server`。

日常改源码只需要上传二进制。确实修改生产配置时，另外维护一份
`config.production.json`，确认其中为 `0.0.0.0:8081` 和
`"environment": "production"` 后再上传：

```powershell
scp .\config.production.json user@172.16.103.16:/home/user/ai_server/config.json.new
ssh user@172.16.103.16 "mv /home/user/ai_server/config.json.new /home/user/ai_server/config.json && sudo systemctl restart ai-server"
```

不要上传本地开发用的 `config.json`，它默认监听 `127.0.0.1:8080`。

新版本异常时可回滚：

```powershell
ssh user@172.16.103.16 "cp /home/user/ai_server/ai-server.bak /home/user/ai_server/ai-server && sudo systemctl restart ai-server"
```

如果实际使用 `root@172.16.103.16` 上传，上传后要恢复文件属主：

```powershell
ssh root@172.16.103.16 "chown user:user /home/user/ai_server/ai-server /home/user/ai_server/config.json"
```

## ARM64 Linux 构建

```powershell
cd ai_server

# 先在当前 Windows 架构执行测试
go test ./...
go vet ./...

$env:GOOS = "linux"
$env:GOARCH = "arm64"
$env:CGO_ENABLED = "0"
go build -trimpath -ldflags="-s -w" -o bin/ai-server .
Remove-Item Env:GOOS
Remove-Item Env:GOARCH
Remove-Item Env:CGO_ENABLED
```

## 目录结构

```text
ai_server/
├─ main.go              # 启动、关闭和日志
├─ config.go            # JSON 配置加载与校验
├─ api.go               # 路由、响应和中间件
├─ maintenance.go       # 维护 HTTP 接口和公共类型
├─ maintenance_fastapi.go # FastAPI 客户端和响应映射
├─ maintenance_service.go # 扫描调度、工单生成和详情聚合
├─ maintenance_store.go # 本地工单持久化
├─ maintenance_stream.go # 维护事件 SSE
├─ maintenance_test.go  # 维护接口、配置和映射测试
├─ assistant.go         # 聊天 SSE 代理
├─ conversation.go      # 会话管理 JSON 代理
├─ api_test.go          # 配置、路由和中间件测试
├─ assistant_test.go    # 聊天代理测试
├─ conversation_test.go # 会话代理测试
├─ config.example.json
├─ go.mod
└─ README.md
```
