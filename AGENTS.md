# AGENTS.md — ShotCraft 开发协作指南

本文件用于在切换到 `shotcraft` 目录开启新对话时，快速对齐项目背景、目标、上游依赖与开发约定。

## 1. 项目一句话目标

构建一个**自动化摄影技巧图文生成项目 + Agent Skill**（`shotcraft`），自动产出类似对标案例（`阴天窗边庭院｜御姐清冷风 人像拍照姿势`）的实拍感摄影攻略：包含**连贯多姿势示范组图（6~9 张）** + **结构化摄影技巧文案（场地、穿搭妆发、道具、光线参数、逐组姿势拆解、实用 Tips）**。

## 2. 上游核心依赖（必读）

1. **`https://github.com/atuizz/posewear`**
   - 作用：提供 12 个分类参考素材库（姿势、深度姿势、人像、表情、发型、服装、动画服装、历代服饰、场景、光影、道具、家具）。
   - 关键特性：仓库内置只读 stdio MCP Server（`mcp/server.mjs`）和选图 Skill，可直接按机位/视角检索并输出参考图直链与中英提示词。
   - 接入边界：详见 `references/upstream-integrations.md`。

2. **`https://github.com/ShirahaTobisa/narra-image`**
   - 作用：基于 `0401lucky/narra-image` 修改的公益高颜值生图站源码（Next.js + Prisma + PostgreSQL + Go Worker），支持多渠道 OpenAI 兼容协议与 `gpt-image-2`（1K/2K/4K/自定义比例）及多参考图生图。
   - 关键考量：自动化流水线可通过其自部署后端接口、或直接使用同款 OpenAI 兼容生图渠道完成批量出图。

3. **对标参考文章**
   - 链接：`https://mp.weixin.qq.com/s/GG12sRy7cMpt86I52KiwAA`
   - 标题：`阴天窗边庭院｜御姐清冷风 人像拍照姿势`
   - 完整结构拆解已沉淀至 `references/benchmark-wechat-portrait.md`，后续开发撰稿器与模板时直接以该文件为准。

## 3. 核心设计原则

- **双形态共生**：既是可独立运行的 Python CLI 自动化流水线（`src/shotcraft/`），也是开箱即用的 Agent Skill（根目录 `SKILL.md`）。核心规则与模板放在 `references/` 和 `templates/`，两套形态共享同一份知识资产。
- **人物与场景一致性优先**：同一篇文章的 6~9 张配图必须锁定同一个「人像参考 + 穿搭 + 发型 + 场景/光线基调」，仅切换「姿势 + 机位/景别 + 局部道具/表情」。
- **图文严格对齐**：文案里写到的每一组动作（如「侧身坐浴缸沿单手轻扶、低头垂眸」），必须来自实际选中的姿势卡与最终出图结果，杜绝图文不符。
- **适配器解耦**：`adapters/posewear.py` 与 `adapters/narra_image.py` 保持接口清晰，方便切换本地 PoseWear / MCP / 远程静态索引，以及切换 Narra-Image 自建站 / OpenAI 兼容中转 / 本机 ComfyUI。

## 4. 下一步建议开工顺序

新对话开始后，建议按以下顺序推进：
1. 确认运行环境：本地是否已 clone `atuizz/posewear` 与 `ShirahaTobisa/narra-image`（或准备用哪家 OpenAI 兼容生图 API）。
2. 先打通 `adapters/posewear.py`（能根据主题自动返回 1 套锁定的基础素材 + 6 张差异化姿势参考）。
3. 再打通 `adapters/narra_image.py`（能吃进参考图 + 编译后的提示词，稳定批量出图并落盘到 `outputs/<slug>/images/`）。
4. 完善 `pipeline/writer.py` 与 `templates/`，输出可直接粘贴到微信公众号（小绿书/长文）和小红书的最终成品包。
5. 完善 `SKILL.md` 的触发条件、工具调用流程与质检标准，做端到端实测。
