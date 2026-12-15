# FVideo 视频拆解服务

[jade video](<jade video/>) 保存与这版 FVideo Studio 配套的本地服务、网页、启动脚本、离线测试和地域化开场样稿。制作台的「爆款仿创」与两个拆解页面共用这个服务。

## 更新已有安装

FVideo 在项目旁边的 `jade video/jade_lab/server.py` 查找服务。保留原有的 `fvideo` 和 `jade video` 两个相邻目录。确认本机没有正在执行的拆解任务后，可在仓库根目录把本次的代码同步到已有安装。

```bash
rsync -a --exclude='jade_lab/data/' --exclude='__pycache__/' "companion/jade video/" "../jade video/"
```

重启本地拆解服务后，打开制作台检查参考库。Mac 客户端需与同一分支的 Python 后端配套使用。

## 迁移到新电脑

在新电脑上恢复原有的 `jade video` 资料目录，包括视频、`锦蝉母题`、`showroom_copy` 和 `jade_lab/data`。[生成资料归档](../archive/fvideo_history/materials/jade_video/)保存已同步的拆解数据、逐帧样图和成果。相同图片的实际位置可查[文件映射](../archive/fvideo_history/materials/files.jsonl)。原片仍需从原电脑单独迁移。

恢复后可在 `../jade video/jade_lab` 内执行 `python3 -m unittest discover -v` 核对 96 套参考和两个独立剪辑。详见[操作说明](<jade video/jade_lab/README.md>)和[地域化开场样稿](<jade video/jade_lab/成果/地域化开场试改/试拍方案.md>)。
