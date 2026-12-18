# 签到日历：卡池快照校验重构报告

**P0 已完成。** `gacha/catalog.py` 把角色索引、招募池、铸模池、金票商店四个阶段提成私有函数。入口从 184 行变为 58 行；没有修改任何阶段的校验语句。错误文字、先后顺序、返回值的类型和次序都保留。只有这一个产品文件改变。

- 代码提交：`664cb7d721e24f042a3f4b5baabe169734368299` · `refactor(catalog): 拆分卡池快照校验阶段`。基线 `b335c9182c2aefc6217c8d92b5394dc0ea817129`。
- 验证环境：隔离的 Linux / Python 3.12.16 / AstrBot 4.30.5，使用测试临时库与内置快照，不读用户存档。
- 不涉及 SQLite、依赖、对外 API、前端、规则 #8 或 P1，未触发相关失败回滚。本轮不合并或部署。

| 验证 | 改前 | 改后 |
| --- | --- | --- |
| 普通全量 pytest | 248 通过，1 个原有跨月失败 | 同样 248 通过，且为同一失败 |
| 原有跨月用例，独立诊断 | 测试时钟固定在 2026 年 11 月 28 日后通过 | 同条件通过 |
| 卡池定向 pytest | 3/3 | 3/3 |
| 对照解析结果 | 冻结 97 个输入的结果 | 97/97 一致（8 个有效、89 个拒绝）。另由独立审查比较 1,325 组输入，全部等值。校验阶段的语句还做了 AST 核对 |
| Ruff / compileall | 通过 / 通过 | 通过 / 通过 |
| 143 文件打包和 AstrBot SDK 解包加载 | 通过 | 通过；清单相同，只有 `gacha/catalog.py` 内容哈希不同 |

普通全量中失败的仍是 `test_legacy_db_migration_backup_and_end_to_end_flow`：用例载入 11 月记录，再用当前月份读月历，12 月运行时断言为 `2 >= 3`。为诊断单独固定测试时钟，不动产品代码或仓库内测试，也不宣称普通全量全绿。Chromium 下载不可用，未跑视觉预览；安装包内模板与素材未变。未验证真实 QQ 投递或 Python 3.13。

在正确命名的插件 checkout 内，安装 `requirements-dev.txt` 后可复跑：

```sh
python -m pytest -q
python -m ruff check .
python -m compileall -q .
python scripts/package.py --output /tmp/checkin-calendar-review.zip
python scripts/verify_package.py /tmp/checkin-calendar-review.zip
```

回滚此次代码提交（在包含它的干净分支上执行，不用强推）：

```sh
git revert 664cb7d721e24f042a3f4b5baabe169734368299
```
