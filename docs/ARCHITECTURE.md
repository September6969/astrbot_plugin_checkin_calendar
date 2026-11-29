# 插件架构与开发约定

## 运行路径

`main.py` 注册 AstrBot 正则入口，把命令交给签到或招募适配模块。两套适配器共享配置、身份序列化、消息去重键、渲染资源与 OneBot 路由。业务模块只依赖 Python 和 SQLite，平台回复组合留在适配器。

| 职责 | 主要模块 |
| --- | --- |
| 配置与资源装配 | `config.py`、`runtime.py` |
| 签到、撤销、历史、排行与风险 | `store.py`、`risk.py` |
| 招募与兑换的规则和编排 | `gacha/catalog.py`、`gacha/engine.py`、`gacha/collection.py`、`gacha/service.py` |
| 招募共用查询结果 | `gacha/queries.py`，展示时投影到文字或模板 |
| SQLite 生命周期与招募写入 | `database.py`、`gacha/schema.py`、`gacha/repository.py`、`gacha/state.py`、`gacha/rewards.py` |
| 图片、动图与平台投递 | `rendering.py`、`rendering_jobs.py`、`roulette.py`、`gacha/presentation.py`、`adapters/onebot.py` |

```mermaid
flowchart TD
    A["AstrBot 入口"] --> B["签到命令适配"]
    A --> C["招募命令适配"]
    B --> D["签到存储与纯风险计算"]
    C --> E["招募服务与统一查询"]
    E --> F["招募仓储与连接内读写"]
    D --> G["同一 SQLite 文件"]
    F --> G
    B --> H["本地 Chromium 与动画任务"]
    C --> H
    B --> I["OneBot 平台投递"]
    C --> I
```

## SQLite 事务

插件启动在一个写事务内先创建并回填签到历史，再初始化招募。保留 `history_migrations` 和 `gacha_migrations` 版本行。既有 `gacha_meta.cutoff_entry_id` 固定使用首次招募上线的值。升级失败时保留迁移前数据，后续可以重新初始化。

写请求在 `BEGIN IMMEDIATE` 后查询幂等键和余额，使用同一个连接修改记录、资源和历史。签到与撤销通过同一连接的奖励回调联动招募资格。十连、铸模、兑换分别独立提交。SQLite 等锁上限为 15 秒。命令写入结果不确定时先用只读命令核对，应用层不重试写入。

身份键仍为 `[平台实例, 机器人, 发送者]` 的原 JSON 文本。招募各写命令、管理员重置和普通签到各自延续原消息键。添加新的表或索引时，应提供合成旧库升级、重复初始化、事务失败回滚和解包启动证据。备份与回滚操作见 [README](../README.md)。

## 图文与后台任务

图鉴、统计和商店各查询一次，图片失败直接对原结果做文字投影。招募历史先计算页界，再用单条分页查询读取当页会话和 SSR 槽位。月历状态和统计各自保持 SQLite 读快照内的数据一致。

Chromium 按需启动且串行复用，每次截图用新离线上下文。静态编码和 GIF 编码分别只有一个线程槽。两种 GIF 共用 GIF 槽，过载时直接展示结果。等待超时后，旧线程继续占槽直到完成。插件卸载关闭准入、取消未完成的预渲染、等待已有编码并关闭浏览器。静态图片保留至过期以供宿主上传。招募在确认结算发送后撤回 GIF，转盘在返回打卡结果前撤回。

## 回归与证据

修改命令和存储时用实际 AstrBot SDK 入口测试，并补充相应的旧库、并发或故障场景。表现层变更可运行 `preview.py`、`preview_history.py`、`preview_ranking.py`、`preview_redesign.py` 和 `preview_animation.py` 核对正式模板与素材。所有这些脚本使用合成数据。

CI 对 Python 3.12 和 3.13 运行静态检查、测试、编译和解包加载。3.12 另生成 Chromium 与 GIF 预览。需要单核性能对照时，手动运行 CI 并提供完整 `baseline_sha`。必要时用 `candidate_first` 反转先后顺序。可选的视觉兼容检查适用于预计维持像素的重构，在同一 runner 比对两套代码的合成素材。基准说明见 [BASELINE.md](refactoring/BASELINE.md)。
