# ShotCraft

> **自动生成高颜值人像与摄影技巧图文攻略的自动化引擎 & Agent Skill**  
> 结合 [PoseWear](https://github.com/atuizz/posewear)（12 大参考图库 + 本地离线索引/MCP）、[Female Portrait Director](https://github.com/liyue-aigc/female-portrait-director)（V1.6 导演级五段提示词优化）与 [Narra Image](https://github.com/ShirahaTobisa/narra-image)（`gpt-image-2.5-sunburst` / `2.6-sunburst` 多参考图生图），一键产出风格统一、动作可复刻的 6~9 张连贯示范组图与多平台图文攻略（微信公众号图集/长文、小红书）。

---

## 实拍感成片案例（Example）

完整成品包见 [`examples/cafe-burgundy-knit/`](examples/cafe-burgundy-knit/)（固定人像身份 + `AUT-0012` 酒红针织穿搭 + 固定咖啡馆场景与午后窗光，不同镜头合理融入木椅、大理石圆桌、拿铁杯、红玫瑰花束、35mm 复古胶片机、黑色头戴耳机等物件）：

![秋日窗边咖啡馆｜复古酒红法式松弛感 6 张连贯示范组图](examples/cafe-burgundy-knit/preview_6shots.png)

- **公众号小绿书 / 图集版**：[`examples/cafe-burgundy-knit/wechat-album.md`](examples/cafe-burgundy-knit/wechat-album.md)
- **公众号图文长文版（含逐张配图拆解）**：[`examples/cafe-burgundy-knit/wechat-article.md`](examples/cafe-burgundy-knit/wechat-article.md)
- **小红书精简笔记版**：[`examples/cafe-burgundy-knit/xiaohongshu.md`](examples/cafe-burgundy-knit/xiaohongshu.md)
- **完整复现配置与导演提示词**：[`recipe.json`](examples/cafe-burgundy-knit/recipe.json) · [`prompts/`](examples/cafe-burgundy-knit/prompts/)

---

## 核心流水线架构

```text
选题 / 自定义人像 + 风格 Brief
   │
   ▼
[1. Planner 拍摄企划] ──────► 随机规划 6~9 组互补景别（全身 / 七分身 / 半身 / 特写）与视线节奏
   │
   ▼
[2. PoseWear 选材配组] ─────► 锁定固定人像/服装/场景/光影 + 抽取多机位姿势线稿/表情/合理场景物件
   │                          并生成编号参考拼图（board / grid）
   ▼
[3. Director 提示词优化] ───► 接入 female-portrait-director：角色锁表 + 唯一主 Route/Overlay + 五段式导演扩写
   │
   ▼
[4. Narra-Image 顺序出图] ──► 默认 gpt-image-2.5-sunburst（失败自动回退 2.6-sunburst），单路防限流 + 视觉质检
   │
   ▼
[5. Technique Writer] ──────► 严格对照实际成片撰写前期准备、逐组姿势拆解、设备参数与实用 Tips
   │
   ▼
[6. Multi-Platform Export] ─► 同步导出公众号小绿书、公众号长文、小红书笔记与完整溯源 manifest
```

## 上游项目分工

| 依赖项目 | 作用 | 对接方式 |
| :--- | :--- | :--- |
| [atuizz/posewear](https://github.com/atuizz/posewear) | 12 大参考素材库（姿势线稿/深度图、人像、表情、发型、服装、场景、光影、道具、家具） | 本地离线索引 `local_index` / 本地 `mcp/server.mjs` / 缓存同步 |
| [liyue-aigc/female-portrait-director](https://github.com/liyue-aigc/female-portrait-director) | 模块化人像提示词导演 Skill（20 条主 Route、7 条气质 Overlay、参考图角色锁定规范） | 稀疏检出至 `vendor/female-portrait-director/skill/` + 本地/LLM 双引擎 |
| [ShirahaTobisa/narra-image](https://github.com/ShirahaTobisa/narra-image) | 高颜值 AI 生图与异步队列后端（支持多图参考、`gpt-image-2.5-sunburst` / `2.6-sunburst`） | 站内 Cookie 接口 / OpenAI-compatible `/images/edits` 双轨适配 |

> **合规与版权提示**：PoseWear 代码采用 MIT 协议，部分上游参考原图不允许直接原样商用转载；Narra Image 采用 AGPL-3.0 协议；Female Portrait Director 采用 MIT 协议。ShotCraft 仅将 PoseWear 作为构图与动作参考输入生图模型，仓库 `examples/` 中仅收录 AI 二次渲染成片与自产文案，不包含上游非商用原图（详见 [`references/upstream-integrations.md`](references/upstream-integrations.md)）。

## 目录结构

```text
shotcraft/
├── SKILL.md                             # Agent Skill 定义（可直接被智能体加载）
├── AGENTS.md                            # AI 协作开发架构与约定
├── pyproject.toml                       # Python 包与 shotcraft CLI 配置
├── .env.example                         # 环境变量与 API 配置模板
├── examples/
│   └── cafe-burgundy-knit/              # 完整 6 连拍成片 + 三端攻略文案 + 复现配置示例
├── configs/
│   ├── pipeline.example.yaml            # 流水线默认参数（随机 6~9 张、画幅、模型策略）
│   └── mcp.posewear.example.json        # PoseWear MCP Server 接入示例
├── references/
│   ├── benchmark-wechat-portrait.md     # 对标爆款图文结构拆解
│   ├── photography-taxonomy.yaml        # 摄影技巧/风格/布光/机位词库
│   └── upstream-integrations.md         # 上游对接与许可边界说明
├── templates/
│   ├── wechat-album.md.j2               # 微信公众号图集（小绿书）模板
│   ├── wechat-article.md.j2             # 微信公众号图文长文模板
│   └── xiaohongshu.md.j2                # 小红书图文笔记模板
├── src/shotcraft/
│   ├── cli.py                           # CLI（plan / posewear / series / run）
│   ├── models.py                        # 核心数据结构
│   ├── adapters/
│   │   ├── posewear.py                  # PoseWear 三模式适配器 + 提示词编译
│   │   └── narra_image.py               # Narra-Image（2.5 主用 / 2.6 回退）& OpenAI 兼容适配器
│   └── pipeline/
│       ├── planner.py                   # 选题企划（默认随机 6~9 张）
│       ├── board.py                     # 参考画板 / 九宫格素材拼图渲染器
│       ├── director.py                  # Female Portrait Director 五段式提示词优化器
│       ├── runner.py                    # 多张连贯组图端到端批处理引擎
│       ├── writer.py                    # 三端摄影攻略文案渲染器
│       └── publisher.py                 # 成品包导出器
└── outputs/                             # 本地运行输出目录（已 gitignore）
```

## 快速开始

```bash
# 1. 安装依赖
pip install -e ".[full]"

# 2. 复制并填写本地配置（Narra-Image Cookie / 模型等，.env 已 gitignore）
cp .env.example .env

# 3. 首次同步 PoseWear 离线索引并生成参考画板 + 导演优化提示词
PYTHONPATH=src python -m shotcraft posewear --topic "阴天窗边庭院｜御姐清冷风 人像拍照姿势" --shots 4

# 4. 使用离线索引 + 自定义 recipe 一键产出完整连贯组图与三端文案
PYTHONPATH=src python -m shotcraft series --recipe examples/cafe-burgundy-knit/recipe.json --mode local_index

# 5. 若单张需定向重绘（例如重绘第 2、5 张）
PYTHONPATH=src python -m shotcraft series --recipe examples/cafe-burgundy-knit/recipe.json --only 2,5
```

## 作为 Agent Skill 使用

根目录的 [`SKILL.md`](SKILL.md) 遵循标准 Agent Skill 规范，可直接被 Antigravity / Claude Code / Codex 等智能体加载。上传一张人像参考图并说明穿搭/场景偏好（或直接给出氛围主题），智能体即可自动完成「随机 6~9 张选材与视觉核验 → 导演提示词优化 → 批量出图与目测质检 → 三端图文成稿导出」。

## 开发进度（Roadmap）

- [x] **Phase 1：素材接入** — 打通 `atuizz/posewear`（`local_index` / `mcp` / `remote_catalog` 三模式），支持参考画板 & 九宫格拼图、本地人像混排与视觉核验覆盖
- [x] **Phase 2：导演优化与生图打通** — 接入 `liyue-aigc/female-portrait-director` V1.6 规则引擎与 `ShirahaTobisa/narra-image`（`gpt-image-2.5-sunburst` 主用 + `2.6` 自动回退 + 防限流顺序出图）
- [x] **Phase 3：三端图文输出** — 基于 `references/benchmark-wechat-portrait.md` 自动生成公众号小绿书、公众号长文、小红书三端文案与完整案例包
- [ ] **Phase 4：自动化增强** — 支持更多 CLI 关键词交互搜图、自动多轮视觉质检与定时选题发布

## License

AGPL-3.0（详见 [`LICENSE`](LICENSE)；第三方依赖与上游素材请遵循各自许可协议）。
