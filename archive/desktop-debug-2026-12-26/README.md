# 松果CAM / SO-101 桌面调试脚本归档

2026-12-26 从 Windows 桌面清理时备份。内容是 2026-12-18 至 2026-12-21 调试松果CAM + SO-101 机械臂抓取时留在桌面的脚本、配置、标定数据、日志和报告。

## 内容

- `pineacam_app_src/`：板端程序源码、PC 执行端、标定与测试
- `boxcal_195/`、`multi195/`：盒中心/五点标定、多物块与语音联调的迭代脚本和报告
- `PineaArm/`：板端自启动应用（公开仓库 `app/` 里已有同一份代码）
- `sweep.py`、`PineaVoice.py/.cmd`、`offline195_test.log`、`_dsh_shell_probe.txt`：桌面散落的调试脚本与日志
- `binary-b64/`：图片、zip、sqlite、非 UTF-8 日志等二进制文件以 base64 文本存放，路径与原文件对应，后缀 `.b64`
- `MANIFEST.tsv`：每个原文件的大小、SHA256 和存放方式

共 249 个文本文件原样存放，51 个文件以 base64 存放（其中 5.1MB 的 `estop.log` 先 gzip 再 base64，存为 `binary-b64/pineacam_app_src/pineacam_app/estop.log.gz.b64`）。`__pycache__/*.pyc` 是可重新生成的字节码，未备份。

## 恢复

文本文件直接取用。二进制文件解码示例（PowerShell）：

```powershell
[IO.File]::WriteAllBytes('pineacam_frame.jpg', [Convert]::FromBase64String([IO.File]::ReadAllText('binary-b64/pineacam_frame.jpg.b64')))
```

恢复后用 `MANIFEST.tsv` 里的 SHA256 校验。

## 说明

- 部署脚本里的板子密码走环境变量/stdin/getpass 输入，仓库里没有硬编码密码或 API Key；配置里的 IP 是当时局域网 DHCP 地址，复用前先确认板子当前 IP。
- 正式作品代码在公开仓库 https://github.com/wjkxy111/-pineacam-so101-grasp 的 `main` 分支；本目录在归档分支 `archive-desktop-debug-2026-12-26` 上，只是桌面调试过程的归档，不影响 main。
- 桌面原件同时移到了电脑 `D:\PineaCAM调试归档-20261226\`，桌面已清理。
