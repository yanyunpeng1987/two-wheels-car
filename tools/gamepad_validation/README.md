# r5 新九字节手柄输入验证

FW-HID-004 的验证页依次记录回中、前后左右、四个肩键、SELECT、START 和推杆关机归零，共 12 项。评分使用采集端提供的 MCU 输入和控制请求。历史实测的固件哈希、覆盖样本及结果见 [r5 验收记录](../../docs/releases/2026-10-14-gamepad-r5.md)。

## 在新电脑上检查评分逻辑

在仓库根目录用 Python 3.10 或更高版本运行以下命令。测试使用标准库和临时目录中的合成快照，覆盖完整 12 项流程、读数过期、计数回退、错误通道、按键档位和关机确认。

```powershell
python -B tools/gamepad_validation/test_validation.py
```

## 接入台架快照

台架采集端由设备维护人员提供。原采集程序在旧工作区的 `build/new-model/deployment/observe.py`，依赖对应固件的 MAP、实际部署目录和本机探针配置。迁移这部分材料时按现场记录核对目标。验证页只读取采集端写出的 JSON。

1. 让采集端在仓库的 `build/new-model/deployment/<会话>/` 中持续发布 `latest-snapshot.json`。字段示例见 `test_validation.py` 中的 `Fixture.sample`。在 `build/new-model/deployment/latest-path.txt` 写入会话目录名，或写入该目录在本机的绝对路径。换电脑后，旧电脑的绝对路径需更新。
2. 在仓库根目录运行 `python -B tools/gamepad_validation/server.py`，用浏览器打开 `http://127.0.0.1:8768/`。评分要求 profile 4、HOST_CLASS、新鲜快照、两路释放且控制请求归零，再根据操作提示推进。快照间断后会重新计时。
3. 每次开始一轮，工具在 Git 忽略的 `build/new-model/validation/run-*/` 保存 `evidence.json` 和有哈希的快照。结果用于核对 MCU 输入与请求，实际行驶和停车时延另按台架方案测量。在启动窗口按 Ctrl+C 结束页面服务。
