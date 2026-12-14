# BlenderWrite 2.1.1 + Blender Sight 2.3.1

[![License: GPL v3+](https://img.shields.io/badge/License-GPLv3%2B-blue.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](#准备环境)
[![Blender: 5.3](https://img.shields.io/badge/Blender-5.3-EA7600.svg)](#准备环境)
[![MCP: 27 Tools](https://img.shields.io/badge/MCP-13%20Sight%20%2B%2014%20Write-2DD4BF.svg)](#核心功能一览)

> **让 AI 真正看懂 Blender，并且安全、可控、可回滚地参与建模与审片。**  
> **Native read/write-separated local MCP servers for Blender 5.3 on Windows — zero network ports, optional N-panel sidebar, compact Sight mode, GPU multi-pass visual inspection, and Git-style branch checkpoints.**

![Architect Desk Lamp built and inspected by BlenderWrite + Sight](docs/images/hero_showcase.jpg)

---

## 为什么做这套双 MCP 引擎？

AI 操控 Blender 最常见的两个痛点是**“看不清”**和**“容易改崩”**：
- 只给一张全图截图，小物件和细节根本看不清，AI 改完不知道哪动了、哪穿模了、哪被挡住了；
- 直接在当前打开的 `.blend` 里裸跑 `bpy` 代码，一不小心误删物体或改坏拓扑，很难干净回退。

**Blender-Sight-Write** 采用**读写严格分离 + 单通道本机队列**架构：
- **零端口、零第三方扩展**：只需在 Blender Scripting 中运行一次 `blenderwrite/connect.py`，通过 `LOCALAPPDATA` 下的本机主线程串行队列同时打通 **Sight（13 个只读工具）** 和 **Write（14 个写入工具）**。
- **支持主流 MCP 客户端**：开箱适配 **Codex、Claude Code、Cursor、Antigravity** 等所有标准 `mcpServers` 客户端。

---

## 核心功能一览

### 1. Blender Sight 2.3.1 — 纯只读视觉检测与质检显微镜（13 Tools / 精简模式 6 入口）

- **GPU 离屏六通道对齐渲染（`blender_passes`） + 像素级物体反查（`blender_pick`）**：使用与主相机完全一致的投影矩阵，离屏渲染 `solid`、`depth`、`normal`、`id`、`wire`、`ao` 六组通道（不污染 Render Result）；点击画面任意像素坐标，直接反查精确物体名。
- **修改投影矩阵的局部高清重绘（`blender_detail`）**：不是把全图裁切放大，而是重算投影矩阵直接高清重绘局部；支持对 `Empty` 控制器自动合并子级网格与曲线包围盒。
- **像素级内外遮挡量化（`blender_visibility`）**：将目标单绘与全景对比，精确算出屏幕可见面积占比，并用颜色区分露出、同组内部遮挡与外部遮挡。
- **改前 / 改后橙色像素差异对比（`blender_observe`）**：锁定基线取景框，高亮标出每一处像素级变化。
- **覆盖率透明的模型与物理体检（`blender_audit`）**：检测重合顶点、开放/非流形边、法线翻转、UV 塌缩/拉伸/重叠、缺图与表面穿插，支持 `expected_contacts` 过滤合理接触，报告开头显式列出 `coverage` 与分页，绝不静默跳过大面数物体。
- **后台分支直检（`blender_branch`）**：无需打扰前台窗口，可直接对 BlenderWrite 的任意后台检查点跑全套 12 项 Sight 视检工具。

![6 Matched GPU Passes and Pixel Pick](docs/images/sight_6passes.jpg)

---

### 2. BlenderWrite 2.1.1 — 安全版本化写入与高频模板引擎（14 Tools）

- **Git 式隔离分支建模（`bw_begin` / `bw_apply` / `bw_history` / `bw_restore` / `bw_export`）**：所有复杂 `bpy` 脚本都在后台隔离副本中执行，每一步保存不可变检查点，默认开启 `protect_deletions` 防误删、支持 `_bw_uuid` 跨重命名追踪，原工程 0 污染。
- **提交前自动质量门禁（`quality`）**：可在 `bw_apply` 提交前自动校验接地误差、贴图缺失和 Sight 相机最小可见率，不达标直接拦截、不推进版本。
- **两步确认热同步与一键撤回（`bw_sync_to_live` / `bw_live_revert`）**：后台验证通过的集合或静态网格可安全同步回当前 Blender 窗口，不满意一键撤回。
- **19 项高频属性原子微调（`bw_live_patch`）**：带乐观锁令牌，安全微调位移、旋转、缩放、显隐、相机焦距/偏移/裁剪/景深、灯光能量/颜色/软硬以及 Principled 基础材质。
- **显式授权受控执行（`bw_live_exec`）**：默认 `connect.py` 拒绝实时任意脚本，仅在主动运行 `connect_trusted.py` 后解锁，并自带 Blender 原生 Undo 点与删除保护。
- **4 组开箱即用高频模板（`bw_template`）**：`repair`（一键修模：焊点/法线/游离/负缩放/补洞）、`ground`（贴地/BVH 贴合支撑面）、`reference`（正交参考底图）、`white_pack`（不毁原材质一键出白灰四视图 + 360° H.264 转台 MP4）。
- **后台进程池复用与检查点瘦身（`bw_prune`）**：连续写入复用后台 Blender 进程，支持按里程碑与空间预算安全清理旧副本。

![Visibility & Quality Gate Comparison](docs/images/visibility_gate.jpg)

| 橙色像素差异对比（`blender_observe`） | 一键白模四视图 + 360° 转台（`bw_template: white_pack`） |
| :---: | :---: |
| ![Orange Pixel Diff](docs/images/observe_diff.jpg) | ![White Pack 4 Views and Turntable](docs/images/whitepack_4views.jpg) |

---

### 27 个 MCP 工具速查

| 服务 | 工具数量 | 工具列表 |
| :--- | :---: | :--- |
| **`blender-sight`**（只读视检） | **13** | `blender_visual_status`, `blender_capture_view`, `blender_camera_contact_sheet`, `blender_inspect_object`, `blender_custom_view`, `blender_check`, `blender_observe`, `blender_audit`, `blender_detail`, `blender_passes`, `blender_pick`, `blender_visibility`, `blender_branch` |
| **`blender-write`**（安全写入） | **14** | `bw_connection`, `bw_live_status`, `bw_live_patch`, `bw_live_revert`, `bw_begin`, `bw_history`, `bw_apply`, `bw_restore`, `bw_preview`, `bw_export`, `bw_sync_to_live`, `bw_live_exec`, `bw_prune`, `bw_template` |

---

## 2.3.1 / 2.1.1 新增特性与使用要点

- **可选 Blender N 面板侧栏（`blenderwrite/blenderwrite_panel.py`）**：在 Blender 偏好设置中从磁盘安装单文件 `blenderwrite/blenderwrite_panel.py`，启用后将目录指向包含 `runtime.py` 的 `blenderwrite` 绝对路径（若文件选择器自动填入 `//` 开头路径，请取消勾选 Relative Path 后重选或粘贴绝对路径）。在 3D 视图按 `N` 打开 **Sight & Write** 面板即可一键连接/断开，并可按选项开启下次启动自动连接普通模式（默认不自动连接；受信任模式仍需断开后另行确认）。原有直接运行 `connect.py` 的流程完整保留。
- **Sight 精简模式（`SIGHT_COMPACT=1`）**：为 Sight 服务设置环境变量 `SIGHT_COMPACT=1` 并重启后，工具列表收敛为 **6 个核心入口**（状态、观察、结构检查、审计、可见率、后台分支），其余 7 项（`capture_view`、`camera_contact_sheet`、`inspect_object`、`custom_view`、`detail`、`passes`、`pick`）仍可通过 `blender_observe` 的 `method` 与 `options` 调用（如 `{"method":"detail","options":{"object_name":"Cube","size":640}}`），显著节省上下文 token。Write 工具列表不变。
- **隐藏视检窗口复用**：每个 MCP 服务最多复用一个隐藏视检窗口，同一路径与文件指纹匹配时直接复用，空闲约 60 秒、低内存、进程退出或任务报错时自动释放；连续调用 `blender_branch` 检查同一版本可复用 Sight 窗口（回包带 `worker_pid` 与 `reused`）。
- **安全缓存清理与临时会话维护**：
  - Write 服务启动时自动检查本版生成的 `gate`、`review`、`visibility`、`camera_frames`、`object` 缓存，默认 14 天后仅清理带完整清单、无额外文件且哈希未变的目录（`BW_CACHE_DAYS=0` 可关闭；历史未标记缓存、白模包和导出文件不会被删除）。
  - `bw_begin` 默认永久会话，仅显式传 `temporary_days`（1–365）时会在超期未更新后自动裁剪中间版本（保留起点、当前版本、最近一个版本及已固定里程碑）。
  - 支持独立维护命令：`python -B blenderwrite/maintenance.py`（仅预览，加 `--apply` 执行）与 `python -B blenderwrite/test_maintenance.py` 验证保留策略。

---

## 准备环境

Windows，Python 3.11 或更高版本，需要 Blender、可用的桌面和 GPU。在源码目录的 PowerShell 里执行以下命令。Blender 不在 PATH 或默认安装位置时，先把环境变量 BW_BLENDER 设为可执行文件的完整路径。

~~~powershell
python -m pip install -r requirements.txt
python -B blenderwrite/verify.py
~~~

默认依赖使用版本范围。要复现原测试环境中的直接依赖，可在干净的虚拟环境中改用 `python -m pip install -r requirements-lock.txt`。此文件不锁定间接依赖。验证通过后，选择下面一种接入方式。

### 支持 mcpServers 的本地客户端

使用 Claude Code、Cursor、Antigravity 等客户端时，如果所用版本支持 `mcpServers` 的 stdio 格式，将下面两个服务合并到客户端现有配置中。无需运行 Codex 安装器。也可以复制 [mcp_config.example.json](mcp_config.example.json) 后编辑。

~~~json
{
  "mcpServers": {
    "blender-sight": {
      "command": "<PYTHON_EXE>",
      "args": ["-B", "<TOOLS_ROOT>/blenderwrite/adapter.py", "sight"]
    },
    "blender-write": {
      "command": "<PYTHON_EXE>",
      "args": ["-B", "<TOOLS_ROOT>/blenderwrite/server.py"]
    }
  }
}
~~~

- `<PYTHON_EXE>` 替换成已安装依赖的解释器绝对路径。运行 `python -c "import sys; print(sys.executable)"` 查看。
- `<TOOLS_ROOT>` 替换成同时包含 `sight` 和 `blenderwrite` 的目录绝对路径。可直接使用解压后的源码目录。Windows JSON 路径可用正斜杠，空格不需要额外引号。两个占位符都要手动替换。
- 在 Blender 的 Scripting 中打开同一目录下的 `blenderwrite/connect.py` 并运行。重启客户端或重载 MCP，核对 `bw_connection` 和 `blender_visual_status` 返回相同 PID。自定义 BW_BLENDER 时，若客户端未继承环境变量，在两个服务配置中分别添加同级字段 `"env": {"BW_BLENDER": "<absolute-path-to-blender.exe>"}`，并替换成真实路径。
- 断开连接时在上述目录执行 `python -B blenderwrite/adapter.py disconnect`。停用服务时只移除新增的两个条目。

### Codex 项目安装

~~~powershell
python -B install.py --project ../my-project
~~~

把 ../my-project 换成已有项目目录。省略 --project 时使用 BW_PROJECT 或当前目录。安装器仅向选定项目复制运行文件并修改项目 .codex/config.toml 的两个 MCP 服务。它会在同一目录备份配置。不要将配置和备份上传到仓库，其中可能包含私人路径和密钥。可用 --python 或 BW_PYTHON 指定服务解释器，默认使用安装器当前解释器。--blender 或 BW_BLENDER 可指定 Blender 可执行文件。否则从 PATH 和 ProgramFiles 查找。自定义路径时先设置 BW_BLENDER 再运行验证。旧版本标准位置的 BlenderWrite-data 在升级时保留。

重开项目会话，在 Blender Scripting 中打开并运行所选项目下的 blender-tools-2.2.1/blenderwrite/connect.py。用 bw_connection 和 blender_visual_status 比对同一个 PID。每个 Blender 进程连接一次。不要同时运行旧连接脚本。安装目录保留两个子目录的相对位置，启动 Sight 使用 blenderwrite/adapter.py sight，启动 Write 使用 blenderwrite/server.py。

测试会在临时目录中启动隐藏的 Blender 原厂场景，使用默认方块及程序生成的物体，不需要下载素材。运行后自动关闭测试进程。

## 断开、信任与回滚

进入配置中使用的工具根目录（Codex 安装后为 blender-tools-2.2.1），运行 python -B blenderwrite/adapter.py disconnect。若需要执行任意实时 Python，先断开再运行 connect_trusted.py。这项权限持续到断开连接或进程退出，包括切换文件之后。默认 connect.py 不允许实时任意脚本。后台编辑仍然运行可信代码，操作系统文件与网络不受保护。请仅在可信环境配合可信客户端使用。

Codex 安装回滚时从源码目录运行 python -B install.py --project ../my-project --rollback。恢复配置，保留程序和历史文件。安装之后若配置另有修改，自动回滚会拒绝覆盖。

## 推荐流程

- bw_begin() 新建空分支，传 source 可从绝对 .blend 路径开始。当前窗口先调用无参数 bw_live_status，再把 token 作为 live_token 传给 bw_begin。保留 session、revision 和 head，每次成功提交后更新 revision。
- bw_apply 传 session、revision、label 和 blocks。示例为 [{"name":"build","code":"bpy.ops.mesh.primitive_cube_add()"}]。每批最多 100 段，提供 bpy、scene、跨提交 JSON 字典 state 和可选 result。默认禁止原有名称消失，明确重命名时可关闭 protect_deletions。后台代码仅限可信 Python，不可自行保存、打开工程或修改外部文件。外部副作用无法回滚。
- 提交前可指定 require 名单和 quality。示例为 {"required_objects":["Cube"],"ground_objects":["Cube"],"ground_z":0,"maximum_ground_gap":0.001,"allow_missing_textures":false,"target":"Cube","minimum_visibility":0.95,"size":512}。只启用需要的条件。贴图检查针对未打包 FILE 图像。接地检查按求值网格最低顶点计算，含穿透。可见率使用 Sight 相机画框内的不透明几何 ID，忽略透明度和后期效果。失败保留报告，不推进版本。视检前需设置相机。
- 后台编辑为本地可写对象分配 _bw_uuid。把已有对象的 ID 存入 state，后续步骤可用 resolve(state["id"]) 定位改名后的对象。新建对象在本批结束时分配 ID。复制导致的重复 ID 会重新分配。返回最多 40 个对象示例。链接库、覆盖对象和实时原件没有强制写入 ID。
- bw_preview 可指定 128 至 1600 的 size。Sight 的 blender_branch 接收 {"session":"…","revision":"…","tool":"blender_detail","arguments":{"object_name":"Cube","size":768}}。可传原 12 个工具名及对应参数。blender_pick 仍从指定的 ID 快照拾取，务必使用该分支生成的快照。图像检查每次启动一个独立隐藏窗口，需要桌面与 GPU。不要把原有的实时 Sight 工具直接当成分支检查。
- bw_restore 可切换到保留的检查点。bw_history 查询历史，bw_export 只写新的绝对 .blend 路径。

## 实时同步和受控执行

bw_sync_to_live 首次传 session、revision、无参数 bw_live_status 的 token，另传 objects 或 collections 名单。检查冲突清单后用同样参数加返回的 confirm 再调用。默认 append 以独立集合追加，重名时保留原件，库加载可能带入依赖项。只选子物体时需包含父级。mesh_data 模式仅替换同名静态单用户网格数据，沿用实时对象的变换。不会合并修改器、动画、复杂绑定或整个场景。需要保留这些内容时优先追加完整集合。

用 bw_live_revert(patch_id) 在同一连接撤回。追加撤回会解除包装集合与场景的链接，保留导入数据块。网格替换会为旧网格设置假用户以便恢复。撤回检查覆盖身份、顶点、部分拓扑及变换等，未覆盖全部材质、UV 和依赖关系。手工修改后先复核，换文件或重启后不要依赖实时撤回。重要工程先建快照。

bw_live_exec 需要受信任连接、无参数状态 token 和 code。变量为 bpy、scene、result。默认 protect_deletions=true，使用 Blender 原生 Undo 点并在异常时尝试撤销。删除检查发生在执行之后。原生撤销不能保证恢复任意代码造成的副作用，尤其是文件、切换工程、插件和多次嵌套操作。不要将它当作安全沙箱。超时先检查实际场景，勿直接重发。

bw_live_patch 使用 bw_live_status(names=[...]) 的令牌，changes 的对象集合必须一致。支持 location、rotation_euler（弧度）、scale、color（对象 RGBA）、hide_viewport、hide_render、lens、shift_x、shift_y、clip_start、clip_end、dof.focus_distance、energy、light_color（RGB）、shadow_soft_size、angle、base_color、roughness、metallic。材质限活动材质中单个 Principled 节点且对应输入未连接。共享、动画和只读数据可能被拒绝。

## 四组模板

bw_template 传 session、revision、action、objects 和 options。对象按名称明确指定，修模前可从 blender_audit 报告中选择目标。前三种修改会提交新版本。

| action | options 示例 | 说明 |
|---|---|---|
| repair | {"weld":0.00001,"normals":true,"loose":true,"negative_scale":false,"hole_sides":0} | 仅法线默认开启。补洞按边数 3 至 12，可能封住设计开口。仅单用户可编辑网格 |
| ground | {"support":"Desk","lift":0.0001} | 不传支撑网格时使用 ground_z，默认 0。BVH 从上方按目标顶点投射，适合无父级、无约束的根网格，不保证曲面间绝对无穿透 |
| reference | {"image":"<absolute-image-path>","width":2,"center":[0,0,1],"view":"front"} | objects 传空列表。front、right、top，中心对齐正交底图 |
| white_pack | {"size":512,"frames":48,"fps":16} | 显式传网格和曲线名单。冻结当前帧求值几何，独立灰模场景，世界轴正、背、右、顶四张 PNG 和 H.264 MP4。耗时较长时降分辨率或帧数 |

## 资源和清理

一个 Write 服务复用一个后台 Blender，每项任务重新加载输入，空闲约 90 秒或可用物理内存低于约 3 GB 时在任务后释放。低内存预览最长边限制为 480。检查点仍为完整文件。bw_prune 传 session、revision、keep_last（默认 5）、可选 milestones（检查点 ID 数组）、budget_mb（软预算）。首次只给计划，确认后带 confirm 重调才删除旧 scene.blend。保留起点、当前版本、永久标记和最近 N 个。历史元数据与报告留存。确认后使用 new_revision。预算不包含白模包和报告。

服务通过 LOCALAPPDATA 中的文件队列通信，无需 DSH。使用同一 Windows 用户、同一安装目录。单项通信限制 512 KiB。其他 MCP 不经过这条队列，请勿并发改同一窗口。

## 许可证

本项目的 Blender Sight、BlenderWrite、安装器、测试和随附文档统一采用 GNU 通用公共许可证第 3 版，或由你选择自由软件基金会发布的任何后续版本。完整英文条款见 [LICENSE](LICENSE)。第三方依赖保留各自的许可证。

SPDX-License-Identifier: GPL-3.0-or-later

Blender Sight and BlenderWrite, including their installer, tests and documentation, are free software. You may redistribute and modify them under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

This project is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY, including the implied warranties of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the complete terms.
