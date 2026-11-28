# 上游项目对接规格与许可边界

ShotCraft 设计为将两个开源生态项目组合成完整的内容生产流水线：

---

## 1. PoseWear (`https://github.com/atuizz/posewear`)

### 核心能力
- **12 个参考素材库**：
  - 姿态：`姿势`（288 套多机位线稿）、`深度姿势`（288 套同机位深度图）
  - 人物造型：`人像`（1,499）、`表情`（95）、`发型`（122）
  - 服饰：`服装`（1,407）、`动画服装`（1,760）、`历代服饰`（57）
  - 环境与物件：`场景`（64）、`光影`（50）、`道具`（32）、`家具`（41）
- **AI 智能体内置 MCP**：
  - 仓库提供只读 stdio MCP Server：`mcp/server.mjs`
  - 接入命令示例：`node "<posewear_repo>/mcp/server.mjs"`
  - 智能体可直接检索图库、挑选精确拍摄角度并返回参考图直链与双语提示词。

### 在 ShotCraft 中的用法
1. **开发期/Skill 模式**：直接通过 MCP 工具让 Agent 检索并筛选素材，产出 `AssetBundle` JSON。
2. **全自动批处理模式**：`src/shotcraft/adapters/posewear.py` 通过 MCP 客户端或读取本地 PoseWear 构建产物索引，自动完成「1 固定底包（人像/服装/发型/场景/光影）+ N 张差异姿势」的组合。

### 许可与安全注意
- 代码与构建脚本为 **MIT License**。
- 图片素材授权独立于代码：部分上游图库（如姿势/服装原图）禁止直接商用或批量原样转载。ShotCraft **仅将其作为 AI 生图参考输入**，不得将原图直接打包发布。
- 官方唯一在线站点为 `https://posewear.pages.dev/`，谨防冒充域名。

---

## 2. Narra Image (`https://github.com/ShirahaTobisa/narra-image`)

### 核心能力
- 基于 `0401lucky/narra-image` 的公益高颜值 AI 生图站修改版（Next.js + Prisma + PostgreSQL + Go Worker 异步生图队列）。
- 支持内置渠道 + OpenAI 兼容生图渠道（`Base URL + API Key`），支持 `gpt-image-2` 的 1K / 2K / 4K、自定义画幅比例、质量参数及多参考图输入。
- `ShirahaTobisa/narra-image` 分支（`draw-aliya`）加固了内容审核与排队策略，定位为面向用户的网页出图站。

### 在 ShotCraft 中的用法
`src/shotcraft/adapters/narra_image.py` 采用**双轨兼容设计**：
- **模式 A（OpenAI-compatible Image API，推荐自动化使用）**：直接对接与 Narra Image 同款的上游 OpenAI 兼容出图接口（支持带多张参考图 `/images/edits` 或 `/images/generations`），最适合无头批处理与并发控制。
- **模式 B（Narra-Image 自部署站 API）**：当你在本地/私服部署了 `narra-image` 实例时，通过配置的站点地址与鉴权凭据提交异步队列任务并轮询结果。

### 许可注意
- `narra-image` 采用 **AGPL-3.0** 协议。
- ShotCraft 通过网络 API/协议边界与其解耦交互，不直接拷贝其 AGPL 源码进本仓库，保持本仓库 MIT 边界清晰。

---

## 3. Female Portrait Director (`https://github.com/liyue-aigc/female-portrait-director`)

### 核心能力
- MIT 开源的模块化人像提示词导演 Skill（V1.6），内置 **20 条主风格 Route**、**7 条气质 Overlay**、`reference-image-lock.md`（多参考图角色锁定规范）与 `prompt-optimize.md`（机械字段转五段式导演提示词）。

### 在 ShotCraft 中的用法
- 稀疏检出至本地 `vendor/female-portrait-director/skill/`（由 `.gitignore` 忽略，保持仓库轻量）。
- `src/shotcraft/pipeline/director.py` 默认拦截并优化所有 PoseWear / ShotCraft 初始提示词：自动生成参考图角色锁表、路由唯一主 Route + 可选 Overlay、输出五段导演式提示词 + 独立负面约束；配置 `LLM_API_KEY` 时可进一步加载本地 `skill/` 规则文件走 LLM 深度导演润色。
