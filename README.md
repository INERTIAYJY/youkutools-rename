# 批量视频命名工具

Windows 中文桌面工具，用于按以下规则批量重命名或复制视频：

`日期-作者-项目-主题-创意类型-原创/迭代-需求库名称-视频名称-横/竖.原扩展名`

## 本地运行

```powershell
python -m pip install -r requirements.txt
python src/main.py
```

软件优先使用便携包内的 `ffprobe.exe`，开发环境则回退到系统 `PATH` 中的 `ffprobe`。它只读取视频元数据，不会转码或改写视频内容。

## 打包 EXE

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

脚本会生成单个 EXE，并从系统 `PATH` 查找 `ffprobe.exe`；也可以传入路径：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -FfprobePath "C:\\Program Files\\ffmpeg\\bin\\ffprobe.exe"
```

生成的 `dist/批量视频命名工具.exe` 可直接运行；如需移动或压缩，请自行复制/压缩该文件。

## 运行测试

```powershell
python -m pytest
```
