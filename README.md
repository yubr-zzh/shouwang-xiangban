# 守望相伴

**长者守护与陪伴助手**

一个面向独居与空巢长者的桌面 AI 伙伴。通过大字、语音和事件摘要提供用药确认、日常问询和陪伴。面向松果 CAM 的软件原型，目前包含 **无外设四幕演示** 和 **电脑外设入口**。

## 一条命令跑通四幕

要求 Python 3.11+。在仓库根目录执行，无需安装依赖、连接外设或设置密钥。

```bash
python -m shenyou demo
```

| 幕次 | 触发与判断 | 可查证结果 |
| --- | --- | --- |
| 一 · 用药确认 | 到点提醒，Mock 摄像头提交模拟登记盒图，MiniCPM Mock 返回 `confirmed / record` | 状态回到待机，写入 `medication_confirmed` |
| 二 · 回应问询 | 模拟长时间无活动，先询问。收到「我没事」，模型返回 `responded / record` | 写入 `check_resolved`，无家庭告警入队 |
| 三 · 无回应升级 | 连续多轮问询都没有回应，次数和间隔取配置 | 写入 `check_escalated`，收件箱出现最后活动时间和问询记录 |
| 四 · 云游与明信片 | 语音指令转写选中西湖，放慢、提问、走完六站，经用户指令发送 | 写入 `postcard_ready`，收件箱出现明信片与当日摘要 |

终端打印脱敏 JSON、模拟屏幕与语音输入效果、模型返回、状态流转和日志路径。每次默认生成独立的 `run/mock-demo-*` 目录。Mock 语音以终端文字代演，西湖画面用六站标题与讲解占位。需要手动指定目录时使用 `--data-dir run/your-demo`，录制证据建议选新目录。

```bash
python -m unittest discover -s tests -v
```

## 架构

```text
Camera / Microphone → 观察与事件 → Agent 状态机
                                      ↕
                         Decisions → MiniCPM / Mock
                                      ↓
                    Display / Speaker + JSONL 事件日志
                                      ↓
                      持久通知队列 → 家庭收件箱 / HTTPS Webhook
```

摄像头抽样在本地计算灰度帧差。药盒确认才提取一张完整事件帧，平时只更新活动时间。桌面麦克风按下「说话」才开启，转写使用本机 Vosk。模型在关键交互返回 `{conclusion, confidence, action, utterance}`，状态机校验结果、置信度和当前任务。给家人的通知由状态机的计时器和用户发送操作控制。模型的 `notify_family` 建议没有直接发信权限。

松果 CAM 可用板端实现替换 `shenyou/ports.py` 内五个接口，沿用状态机和通知策略。板端 CPM Harness 的实际适配、时延及稳定性需要松果 CAM 真机验证。

## 真实 MiniCPM 与脱敏证据

在 [ModelBest MAP 控制台](https://platform.modelbest.cn/console/docs/api/preparation) 获取 API Key，在模型列表核对你的 Key 可用的图像模型 ID。默认使用 `MiniCPM-V-4.7-1B`，地址为 `https://api.modelbest.cn/v1`。用系统环境变量或当前终端的安全凭据注入方式设置 `MODELBEST_API_KEY`。可选覆盖 `MODELBEST_MODEL` 和 `MODELBEST_BASE_URL`（OpenAI 兼容、HTTPS、含 `/v1`）。不要把 Key 写进源码、录屏、配置文件或提交。

```bash
python -m shenyou demo --real
```

此入口使用同一套四幕和真实 MAP 客户端，只上传合成药盒图、脚本转写和任务上下文。家庭通知仍写模拟收件箱。验证 `mode: "real"` 的 `model_response` 与后续状态流转。若药盒确认或口头回应未由真实模型完成，终端会标明降级且退出码为 2。网络、额度、权限、模型结果会影响实际运行。真实记录的提取方法见 [调用样例](examples/README.md)，API 格式参照 [MAP 多模态文档](https://platform.modelbest.cn/console/docs/api/multimodal)。

## 电脑外设与云游素材

可直接打开大字桌面界面并使用文字输入，机器需有 Tk。要开启摄像头、麦克风、语音合成和图文播放，可安装以下可选依赖：

```bash
python -m pip install -r requirements-desktop.txt
python -m shenyou desktop
```

- 复制 `config.example.json` 为 `config.local.json`，按需修改，再以 `python -m shenyou desktop --config config.local.json` 启动。配置包含时间、帧差阈值、音频参数、模型超时和重试、日志保留期及登记盒的可视特征。
- 已安装 OpenCV 时使用默认摄像头。没有设备时仍可用文字确认，无活动检测会等待可用的摄像头信号。在 `voice_model_dir` 配置本地中文 Vosk 模型目录后，可点「说话」录入短句。缺少相应依赖时可用文字。语音播放和明信片使用操作系统语音，需安装系统中文音色。点击「试播提醒」，可手动查看等待确认状态。
- 点「启用采集」并由使用者本人确认，再说「去西湖」。支持「下一站」「放慢」「停止」，旅程中也可提问。默认清单含六站讲解。可从自有或有授权的素材中添加图像与背景音：放进 `assets/journeys/media/`，从 `manifest.json` 的 `image` 和 `music` 引用相对路径，或用 `--manifest` 指定自己的清单。授权使用的家人回传照片也可以添加为下一次旅程的一站。现有工作区视频是参考演示，不属于应用或仓库资产。
- 旅程结束可听模型生成的寄语。长者主动确认发送时，应用以积累在队列中的旅程标题生成一段固定问候并合成 WAV。使用本机家庭收件箱时，WAV 保存在运行目录的 `postcards/`。系统合成不可用时，仍发送旅程摘要。应用只合成系统语音。
- 默认家庭收件箱为本地 JSONL。要接自己的接收端，在**桌面**模式配置 `SHENYOU_FAMILY_WEBHOOK`（HTTPS）和可选的 `SHENYOU_FAMILY_TOKEN`。POST JSON 包含 `notification_id`、`summary` 和可选的 `postcard_wav_base64`。接收端按 `Idempotency-Key` 去重，并在持久接收后回复 2xx。发送失败会入待发队列，按配置间隔重试；程序重启可继续处理未过保留期的记录。真实家庭端须由部署者启用和验证。

## 隐私与边界

- **采集与上传。** 默认 Mock。桌面需本人明确同意。平时摄像头做本地活动检测，真实模式在用药图像确认时最多发一张事件帧，语音只在按键后短时录制并在本机转写。转写、时间、任务状态及必要上下文可能随真实模型请求发往 MAP，原始麦克风音频不会上传。已有云端请求不能通过暂停撤回。
- **保留与删除。** 应用不落盘原始帧、录音或全文转写。模型日志省略话术、密钥、输入文本和图片，只保存结构化判断、置信度及是否使用图像等元数据。事件、家庭收件箱、合成语音明信片的本机保留默认 7 天，启动和跨日执行清理。暂停后可点「清除本机记录」，或在程序退出后运行 `python -m shenyou clear --data-dir run/desktop`。远程平台、Webhook 接收端各自有保存策略，清除本机记录无法删除已发送的副本。真实部署前由部署者确认相关服务条款及数据处理范围。
- **暂停、放置和使用。** 客厅等公共活动区使用，不放卧室或卫生间。暂停会阻止后续采样、录音和新模型请求，取消当前等待和旅程，恢复时重新计算静止时间。设备运行时使用独立运行目录，每个目录同时只启动一个应用实例。
- **守护边界。** 用药事件只记录完成确认交互。静止信号仅用于发起问询，收到明确回应就取消升级；模糊回应会追问，并重新计算连续无回应。应用不会给出诊断、用药建议或防跌倒承诺。家人接收事件摘要与长者主动发送的合成明信片。
- **异常。** API 超时和可重试的网络错误有限次重试；低置信度、缺字段或服务不可用走本地提示与记录。提醒、问询计时和事件落盘可离线运行，模型不可用时可通过「我没事」按钮明确回应。用药确认未完成仅生成待查看的摘要。自动计划仅在应用运行且采集已启用时触发。

## 提交材料

- [三分钟以内模拟闭环拍摄脚本](docs/demo-video-script.md)
- [Mock 调用样例与真实记录填写模板](examples/README.md)
- [测试覆盖与 Git 提交拆分](docs/verification.md)
