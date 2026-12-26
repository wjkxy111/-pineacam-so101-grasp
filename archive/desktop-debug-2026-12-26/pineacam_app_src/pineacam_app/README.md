# 松果CAM桌面抓取程序

一套可直接部署的程序：松果CAM实时识别黑/红/蓝物块，Harness语音理解并选目标，电脑或香橙派执行已验证的SO-101视觉抓放入盒。

## 文件

- `main.py`：松果CAM主程序。独占摄像头实时检测、屏幕框选编号、FPS显示，并提供Harness工具接口。
- `vision_core.py`：纯Python单应性标定、候选编号、颜色/形状分类，不依赖numpy。
- `executor_client.py`：松果CAM到执行端的HTTP客户端，request_id防重复抓取。
- `pc_executor_server.py`：电脑执行端，调用现有`visual_grasp.py`完成抓取、放入同帧检测的唯一盒子、复位。
- `o5_tools.fragment.json`：合并进板上`/root/o5_config.json`的Harness工具声明。
- `agent_prompt.md`：Harness任务提示词。
- `config.example.json`：执行端IP、LAB阈值、桌面标定点配置模板。
- `calibrate.py`：检查标定误差。

## 可选屏幕

在板上已有的 `config.json` 顶层添加 `"display": {"enabled": false}` 可完全跳过屏幕初始化。保留已有标定和相机参数。省略该项或设为 `true` 时尝试显示，若初始化、绘制或输出失败，会打印原因并在本次运行中停止显示。相机检测与工具服务继续运行。释放屏幕后重启程序可恢复预览。

默认配置下，可在板上执行 `curl -X POST http://127.0.0.1:8010/tool/detect_blocks -d '{}'` 检查检测结果。等相机预热后再测，超过两秒没有新帧会返回错误。无头模式仍需相机可用。

## 部署顺序

默认只读。板端用 detect_blocks 的 candidate_id 选择目标，display_id 对应屏幕编号。新检测会令旧编号失效。place_error 非空时禁止抓取。盒高沿用 6 cm 模型（PINEA_BOX_HEIGHT，单位 cm，仅支持 0 到 6 cm，不能从平面图自动测高）。执行端依赖 pywin32，动作去重和急停锁保存在 pc_executor_server.sqlite3 中。

### 盒口中心标定

在 config.json 顶层增加 box_centers，按检测颜色分组，例如 `{"box_centers":{"black":[]}}`。每个样本包含 `pixel` 和 `desk_cm` 两个数对。前者照录 detect_blocks 同帧容器的 pixel_center（全图坐标，预览图有裁剪），后者用尺独立测量盒口几何中心垂直投影相对机械臂桌面原点的厘米坐标，向前、向左为正。勿将 nominal_desk_cm 回填为实测值。

固定盒用一个样本，轮廓中心偏移超过 3 像素即失效。移动盒使用至少三个非共线样本覆盖工作区，三角形面积至少 50 平方像素。程序只在采样三角形内插值。用额外实测点检查误差及净空。保持机位、盒型、高度、朝向一致，改变后重新标定。空配置仍允许检测，禁止发起未标定的放置。原有投影用于诊断与净空估计。placed 仅表示已执行松爪，入盒未经独立验证。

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
