# 松果CAM桌面抓取程序

一套可直接部署的程序：松果CAM实时识别黑/红/蓝物块，Harness语音理解并选目标，电脑或香橙派执行已验证的SO-101视觉抓放入盒。

## 文件

- `main.py`：松果CAM主程序。独占摄像头实时检测、屏幕框选编号、FPS显示，并提供Harness工具接口。
- `vision_core.py`：纯Python单应性标定、候选编号、颜色/形状分类，不依赖numpy。
- `executor_client.py`：松果CAM到执行端的HTTP客户端，request_id防重复抓取。
- `pc_executor_server.py`：电脑执行端，调用现有`visual_grasp.py`完成抓取、放入(20,0)盒子、复位。
- `o5_tools.fragment.json`：合并进板上`/root/o5_config.json`的Harness工具声明。
- `agent_prompt.md`：Harness任务提示词。
- `config.example.json`：执行端IP、LAB阈值、桌面标定点配置模板。
- `calibrate.py`：检查标定误差。

## 部署顺序

1. 电脑启动执行端：`python pc_executor_server.py`，确认局域网可访问8765端口。
2. 松果CAM上把本目录复制到板子，`config.example.json`复制为`config.json`，填电脑局域网IP。
3. 固定松果CAM俯视机位，先运行`main.py`看实时框选；按实拍调整红/蓝/黑LAB阈值。
4. 在桌面已知坐标处放6个标记，记录像素中心填入`calibration.markers`，运行`python3 calibrate.py`，最大误差小于0.5cm。
5. 退出Harness后，把官方`config.example.json`完整复制为`/root/o5_config.json`，合并`o5_tools.fragment.json`，任务提示词填`agent_prompt.md`，前台模式先用audio，把摄像头留给`main.py`。
6. 先手动调用工具验证：`detect_blocks`能返回候选，再语音说“把红色圆柱放进盒子”。

## 安全规则

- 未标定时只识别、不抓取。
- 坐标超出x=8..28、y=-16..16直接拒绝。
- 检测结果15秒过期；过期必须重新检测。
- 同一request_id只执行一次；网络超时返回unknown，禁止换新指令重抓。
- 急停终止控制进程但不切舵机力矩，防止机械臂掉落；人工确认后再复位。
- 全局相机只给粗坐标，腕部相机继续做最后视觉对齐，不写死抓取偏移。

## 已知待实测

- Harness audio模式下摄像头是否确实释放给`main.py`。
- 板上MaixPy版本对`find_blobs`、显示和线程的支持。
- 红/蓝/黑LAB阈值需按实验室光照实拍微调。
- 香橙派执行端后续只需实现同一HTTP接口，松果CAM程序不用改。
