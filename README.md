# 分镜工作台

Windows 本地视频分镜工具，支持定时截图、智能分镜、脚本编辑、AI 分析与 Excel/PDF 导出。

## 运行

安装 Python 3.10 以上和 FFmpeg，将 ffmpeg 与 ffprobe 加入 PATH。安装依赖后运行 python storyboard_app.py。

AI 功能需要在模型设置中填写服务地址、模型名称和 API Key。密钥可由 Windows 当前用户加密保存于本地，不包含在项目中。分析会将所选画面或视频片段发送给所配置的服务商。

镜头识别与 AI 输出需要人工核对。费用预估仅供参考，以服务商账单为准。
