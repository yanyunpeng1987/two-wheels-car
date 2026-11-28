# 在另一台 Windows PC 继续开发

在新电脑首次取项目时，从 GitHub 克隆 `main`。已经有干净的同仓库检出时，在本地 `main` 执行 `git pull --ff-only origin main`。

```powershell
git clone --branch main https://github.com/yanyunpeng1987/two-wheels-car.git Two-wheels-Car
cd Two-wheels-Car
git status --short --branch
python tools/verify_project.py
python tools/verify_android.py
python tools/sync_vscode.py --check
```

## STM32 固件

仓库包含 r5 固件的全部 79 个 Keil 工程输入。安装 Keil MDK、Arm Compiler 6.16 和 `Keil.STM32F4xx_DFP.2.17.1` 后，在仓库根目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1 -Action Rebuild
python tools/verify_project.py --artifacts
```

2026-11-29 在本机从 GitHub 全新克隆后，重建结果为 0 错误、0 警告，HEX 的 SHA-256 为 `89afb248572677cd21a493c526feb026b76bc89b9b60239f59b28bef26e17c6d`，与 r5/p1 交付件一致。需要已验收的成品或历史 r2/r3 时，可单独复制 `BalanceCar-Deliveries` 目录，或将交接包 `Firmware-deliveries.zip` 解压至仓库旁。选用版本及校验方法见[固件交付说明](FIRMWARE_DELIVERY.md)。

## Android APP v40

Git 包含自有 Java、固定输入上的补丁、构建脚本、基线清单及验证记录。另从项目维护者取得私下交接的 `MVTBOT_v40_RebuildInputs_v21base_20261129.zip`。该包保存 1,445 个 v21 工程输入、固定的 Android framework 和原 v21 APK。工具环境使用 JDK 21、Apktool 3.0.3、Android SDK Platform 36、Build Tools 36.0.0，具体路径参数见[模块说明](../Android/MVTBOT/README.md)。

在**全新克隆**的根目录运行以下命令。按实际存放位置修改第一行。已有本地 Android 工作材料时，请在另一个干净检出中恢复。

```powershell
$inputs = '..\BalanceCar-PC-Handoff-20261129\MVTBOT_v40_RebuildInputs_v21base_20261129.zip'
if ((Get-FileHash -LiteralPath $inputs -Algorithm SHA256).Hash -ne '3b9e824be48b4c02a16ad0a8a6b03212b65d241db914960400a753272e3d64a8') { throw 'Android input ZIP hash mismatch' }
Expand-Archive -LiteralPath $inputs -DestinationPath .
python tools/verify_android.py --project-root Android/MVTBOT/project
powershell -NoProfile -ExecutionPolicy Bypass -File Android/MVTBOT/tools/Build-MVTBOT.ps1 -Unsigned
```

正式签名由原证书持有人单独办理。Windows DPAPI 密文与账户环境相关，请按现有签名备份流程恢复。全部历史导入资料的核验需要完整的 `materials/import-manifest.json` 及其对应文件，日常重建使用上面的最小输入包。

## 验证工具与历史

- [r5 手柄验证页和离线自测](../tools/gamepad_validation/README.md)支持检查 12 项评分流程。实际台架采集需配套的现场配置和采集端。
- [版本矩阵](RELEASE_MATRIX.md)记录 APK 与固件的配对及各自的验收范围。APP v22 的原始提交 `4cda2ca`、`aa00024` 可用 `git show` 查看。继续开发从当前 `main` 建分支。
- 实机原始日志、板级读回和现场部署配置保存在受控归档。需要复盘某次试验时按对应验收记录的日期和路径向维护者取用。
