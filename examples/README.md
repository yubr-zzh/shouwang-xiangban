# 调用样例

- [mock-events.jsonl](mock-events.jsonl) 是离线四幕和一次人为模拟超时的实际程序输出节选。所有模型结果来自 Mock 或测试替身。
- [real-template.json](real-template.json) 是留空的真实记录模板。没有 MAP Key 时不要填写推测结果。

## 真实调用如何取证

1. 以本机环境变量注入模型密钥，运行 `python -m shenyou demo --real --data-dir run/real-evidence`。从新的运行目录取证。
2. 在事件文件中取同一次观察的 `observation`、`model_request`、`model_response` 及后续状态流转。对照时间与任务，确定真实响应驱动了预期动作。
3. 把请求的脱敏元数据（任务、状态、图像张数、是否有转写、尝试序号）和真实响应的结构化摘要填入模板。话术在日志中已省略。若有错误，附上 `model_error` / `model_fallback`；没有重试则保持空数组。
4. 正式记录前再确认不含 API Key、Authorization、条形码或二维码、人物图像、录音、姓名、完整转写及终端环境变量。记录缺失时标记「未验证」。

日志中的 `mode: "real"` 请求只能证明应用尝试了调用。收到合法的 `model_response` 且进入对应状态，才是闭环证据。脱敏日志中没有原始响应正文。
