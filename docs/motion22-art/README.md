# motion.22 美术来源

正面原画来自项目 references/canonical-base.png。喂食与捧杯各自使用同一正面锚点、单独生成的 121 帧、24 fps 的 Seedance 镜头。first.png 为输入参考，prompt.txt 为对应提示词，raw.mp4 为原始输出。两段输入的首尾参考相同。

运行桌宠和构建 Windows 包直接使用 assets/lulu 中的定稿图集。离线美术脚本依赖工作区 runs/lulu-motion20-short-paws/qa/bake_art.py 以及其引入的 motion.16、motion.17 辅助工具。在完整美术工作区根目录运行 build_art.py idle movie、cup_art.py、finish_edges.py、fallback.py。idle-frame_001 的高清图直接取 neutral((384,416))。角色逻辑坐标仍为 192×208，高清图为 384×416。
R2 以 review-ready 的核准 Source ZIP 为输入。在独立解包树加入 rebake_r2.py 和 stretch-raw.mp4，从工作区根目录运行该脚本，阶段参数依次为 movies everyday stretch grade film_rims fallback。原伸展片来自 lulu-action-batch-20261127/jobs/07-stretch/raw.mp4。脚本先绑定当前树的动画变换，再导入历史烘焙工具。阶段都以基线资产为输入，重复执行须重新解包。安装与运行不需要离线烘焙工具。

## 高清等待循环

高清版沿用 `notice-waiting` 的最后一帧（索引 7）作为双爪合拢的基准姿势。用项目的 72 帧标准版 `expression-waiting` 对齐头部动作，保持双爪、挎包和脚的位置稳定。首尾两帧都与入场末帧一致。标准版、入场和其他表情的图集保持原样。

如需单独重建，在项目根目录用 Python 3.11、Pillow 13、NumPy 2.4 和 OpenCV 5 运行以下命令。输出目录必须尚不存在。

```powershell
python tools/build_waiting_detail.py --output .\waiting-detail
```

输出为 `expression-waiting-motion22-2x.webp` 和同名的 `.zip`。前者是 8 列、9 行的整图，后者包含从 `0.webp` 到 `71.webp` 的逐帧文件。两者应逐帧一致。脚本不会覆盖 `assets/lulu/clips` 下的定稿。运行桌宠无需安装离线工具。

## 表情切换时的手臂和挎包

本目录中以 `original-join-` 开头的八张标准图集保留了项目原稿。每张图集含五组起始姿势，每组七帧。每组首尾沿用原稿，动作时长不变。

从开心转为等待时，使用本项目 `expression-failed` 第 16 帧的弯肘姿势和过渡自身的合爪姿势，替换残留的手臂轮廓。等待转为哭泣时，按原有低头时机落下双手，保持小包两只眼睛完整。修整范围局限在手臂、挎包和相邻边缘。

另六张 `motion4` 图集覆盖等待转思考、失败或说话，哭泣转思考或失败，以及思考转等待。手掌经过小包时沿用同一弯肘姿势，再分两步放下或收回。思考时保留托腮的手，哭泣起手只调整捂脸与抱胸的两组。重建后可运行 `tests/test_emotion_joins_motion14.py` 中的测试，核对原画锚点、五官、脚、手臂轮廓和小包双眼。

在项目根目录运行 `python tools/build_expression_joins.py --output .\expression-joins` 可从八张原始图集重建。脚本使用 Pillow，输出到新目录。桌宠直接读取 `assets/lulu/clips` 中的定稿。
