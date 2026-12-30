# CreatorKit

基于本仓库 yt-dlp 的**自媒体素材采集工具**：粘贴链接 → 下载视频或音频 → 拿到逐字稿 → 生成一份可以直接写文案的 Markdown 笔记。

- **全球站点**：yt-dlp 支持的上千个网站都能用——YouTube、B 站、抖音、TikTok、小红书、微博、Facebook、Instagram、X……
- **文字优先用平台字幕**：有人工字幕就用人工字幕；其次用平台自动字幕（YouTube 原语言自动字幕、B 站 AI 字幕）。**不会**用“自动翻译”的字幕。
- **没有字幕就本地语音识别**：faster-whisper + `large-v3-turbo`，有 NVIDIA 显卡自动用 GPU，全程离线，不上传任何内容。会把视频标题和标签作为提示词，提高人名、游戏名等专有名词的准确率；按词级时间戳重新断句，字幕可直接导入剪映。
- **简繁统一**：输出统一转成简体 / 台湾繁体 / 香港繁体（可关闭）。
- **直接写进 Obsidian 库**：一条视频一篇笔记（按博主分文件夹），视频放在笔记旁的 `assets/笔记名/`；字幕、元数据等机器文件放在库外。自动维护 `索引.md`，重复链接自动跳过——笔记挪动、改名后也认得出来。

> 日常使用看 [使用说明.md](使用说明.md)：怎么采集、怎么更新 cookie、报错怎么办。

## 最简单的用法：双击

1. 双击 `creatorkit\采集素材.cmd`，会弹出一个黑色窗口。
2. 把链接粘贴进去（右键或 Ctrl+V）。可以直接粘贴抖音 / B 站 App 里“分享 → 复制链接”得到的整段文字，工具会自己找出链接；一次可以粘贴多个。
   也可以把电脑里的视频/音频文件**拖进窗口**，直接转成文字。
3. 按两次回车，再输入 `1`（视频+文字）/ `2`（音频+文字）/ `3`（只要文字），回车。
4. 完成后会自动在 Obsidian 里打开这篇笔记（素材库不在 Obsidian 库里时打开所在文件夹）。
5. 窗口不用关，接着粘贴下一个链接即可。

## 安装（Windows）

需要 Python 3.11+ 和 ffmpeg（`ffmpeg` 能在命令行运行即可）。

```powershell
# 有 NVIDIA 显卡
powershell -ExecutionPolicy Bypass -File creatorkit\setup.ps1
# 没有 N 卡
powershell -ExecutionPolicy Bypass -File creatorkit\setup.ps1 -Cpu
```

脚本会创建 `.venv`、以可编辑模式安装本仓库的 yt-dlp 和 CreatorKit，并生成 `%USERPROFILE%\.creatorkit.toml`。
之后用 `creatorkit\ck.cmd` 运行；把 `creatorkit` 目录加进 PATH 就能在任何地方直接敲 `ck`。

检查环境：

```powershell
ck doctor
```

## 用法

```powershell
# 下载视频 + 字幕/逐字稿 + 笔记（默认）
ck get "https://www.youtube.com/watch?v=xxxx"

# 只要音频（播客、访谈）
ck get -m audio "https://www.bilibili.com/video/BVxxxx"

# 只要文字：有字幕直接拿字幕，没有就临时下载音频识别完再删掉
ck get -m text "https://www.douyin.com/video/xxxx"

# 一次多个链接 / 从文件读取（每行一个，# 开头是注释）
ck get URL1 URL2 URL3
ck get -f links.txt

# 合集、频道、收藏夹：最多处理 20 条
ck get --max 20 "https://www.youtube.com/@somechannel/videos"

# 抖音遇到验证码：显示浏览器窗口，手动完成验证
ck get --show-browser "https://www.douyin.com/video/xxxx"

# 输出繁体（台湾用语）
ck get --script hant URL

# 已经有字幕也强制用语音识别（字幕质量差时）
ck get --asr always URL

# 本地文件转文字（生成同名 .srt / .txt / .md）
ck transcribe 录音.m4a 采访.mp4

# 笔记模板更新后：用已保存的数据重新生成全部笔记（不重新下载，保留“我的笔记”里写的内容）
ck rebuild

# 把旧版素材库（每条一个文件夹的结构）迁到新结构；旧文件只复制不删除
ck migrate 旧素材库目录 --only Douyin:7682768843856563519
```

## 输出结构

配置里两个目录：`output_dir` 是素材库（放在 Obsidian 库里），`data_dir` 是机器数据（放在库外）。

```
素材库/（output_dir）
├── 索引.md                              ← 所有采集记录，点标题跳到笔记（自动生成）
└── 水球泡/                              ← 按博主分文件夹
    ├── 聊聊流量.md                      ← 笔记，文件名就是标题
    └── assets/聊聊流量/
        └── file-20261122103012345.mp4   ← 视频（优先 H.264 + AAC，剪辑软件兼容性最好）

data_dir/
├── library.jsonl                        ← 采集记录（去重用）
└── Douyin/7682768843856563519/
    ├── meta.info.json                   ← 完整元数据
    ├── transcript.txt                   ← 纯文本全文（按停顿分段，适合直接复制改写）
    ├── transcript.srt                   ← 字幕（可导入剪映 / Premiere）
    ├── transcript.json                  ← 逐句数据（重新生成笔记用）
    └── source.zh-Hans.vtt               ← 平台原始字幕（如果有）
```

附件的放法和命名与 Obsidian 插件 Custom Attachment Location 的规范一致（`./assets/${noteFileName}`、`file-YYYYMMDDHHmmssSSS`），所以在 Obsidian 里挪动、改名笔记时，插件会把视频一起带走。

## 笔记格式

- 开头的 `---` 属性区记录标题、平台、博主、日期、时长、标签、链接、`ck_id`、`用途`，Obsidian 里可以按这些字段筛选。`用途` 自己填（个人成长、给周周、文案素材……）。
- 属性区之后第一样就是视频，引用**只写文件名**：`![](file-….mp4)`。笔记在资源管理器里被挪走、忘了带附件文件夹，Obsidian 也会按文件名在整个库里找到视频。
- 然后是“视频原文”：有章节就按章节分节，较长的视频每约 3 分钟一节，小标题带时间；短视频不分节。
- 不放封面。简介有实际内容时放在原文后面。
- “我的笔记”预设 金句 / 可以借鉴的点 / 选题灵感。重新采集（`--force`）或 `ck rebuild` 时会保留你已经写的内容。
- **工具靠 `ck_id` 认笔记，不靠路径**：笔记在素材库里挪动、改名后，重复链接照样跳过，`--force` 和 `ck rebuild` 会原地更新那篇笔记。移出素材库或删除的笔记，再采集时会重新生成。
- 抖音 / TikTok 等没有标题的平台，取文案第一句（去掉 #话题）作标题；博主文件夹用昵称。文件名里不能用的半角符号换成全角（`?` → `？`）。

## 各平台注意事项

| 平台 | 说明 |
|---|---|
| YouTube | 开箱即用。人工字幕 > 原语言自动字幕 > 语音识别。已装 deno 以支持新版 YouTube 签名。 |
| B 站 | 开箱即用。CC 字幕和 AI 字幕通常**需要登录**才能拿到；不登录会自动转语音识别。登录后还有 1080P+。 |
| 抖音 | 需要 **cookie（douyin.txt）+ 本机 Chrome 或 Edge**。抖音接口需要浏览器端签名，工具会在后台用你的 Chrome 带 cookie 打开视频页，读取页面自己加载的作品数据。遇到验证码时加 `--show-browser`，在弹出的窗口里手动完成。 |
| TikTok / 小红书 / 微博 / IG / X | 公开内容一般直接可用；失败时先补 cookie。 |
| 地区限制内容 | 配置 `proxy` 走对应地区的代理。 |

### 提供 cookie

推荐做法：每个平台导出一个 cookie 文件，全部放进同一个文件夹，配置里写这个文件夹：

```toml
cookies = "E:/CreatorKit/cookies"   # 里面放 douyin.txt、bilibili.txt ……
```

新版 Chrome / Edge（127+）在 Windows 上对 cookie 做了应用绑定加密，yt-dlp 无法直接读取，所以用扩展导出：

1. Chrome 打开扩展 **Get cookies.txt LOCALLY** 的商店页并安装（开源，只在本地导出，不上传）：
   <https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc>
2. 打开要用的网站（抖音 douyin.com / B 站 bilibili.com），需要的话先登录。
3. 点浏览器右上角拼图图标 → Get cookies.txt LOCALLY → **Export**，把下载的文件改名为 `douyin.txt` / `bilibili.txt`，放进上面的文件夹。
4. 运行 `ck doctor`，最后几行会列出每个 cookie 文件包含的网站，确认无误即可。

cookie 过期后（抖音通常几天到几周，B 站约半年）重新导出覆盖即可。用 Firefox 的话可以直接 `cookies_from_browser = "firefox"`。

> cookie 等同于登录凭证，请勿分享这些文件，也不要放进仓库目录。

## 配置

见 [`creatorkit.example.toml`](creatorkit.example.toml)。查找顺序：`--config` 参数 → 环境变量 `CK_CONFIG` → 当前目录 `creatorkit.toml` → `%USERPROFILE%\.creatorkit.toml`。

语音识别模型首次使用时自动从 Hugging Face 下载（`large-v3-turbo` 约 1.6 GB），缓存在 `%USERPROFILE%\.cache\huggingface`。
大陆网络访问不畅时可设置环境变量 `HF_ENDPOINT=https://hf-mirror.com`。

## 开发

```powershell
.venv\Scripts\python -m pytest creatorkit\tests
```

代码都在 `creatorkit/` 下，不改动 `yt_dlp/`，方便同步上游：

```powershell
git fetch upstream
git merge upstream/master
```

| 模块 | 作用 |
|---|---|
| `pipeline.py` | 主流程：解析 → 选字幕 → 下载 → 识别 → 写文件 → 更新索引 |
| `subtitles.py` | 字幕选择规则、多格式解析（srt/vtt/json3/ttml/srv）、逐词重新断句、分段 |
| `asr.py` | faster-whisper 封装，自动 GPU/CPU，中文标点提示词，标题热词 |
| `douyin_browser.py` | 抖音：用本机浏览器打开视频页，读取页面加载的作品数据 |
| `cookies.py` | cookie 文件/文件夹合并 |
| `notes.py` | 笔记和索引生成 |
| `textconv.py` | OpenCC 简繁转换 |
| `config.py` / `cli.py` | 配置与命令行 |
