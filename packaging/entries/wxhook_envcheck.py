"""打包版环境检测入口：wxhook-envcheck.exe。

参数与 python -m wxhook.envcheck 完全一致（--json、--exe 微信安装目录）。
"""

import sys

from wxhook.envcheck import main

raise SystemExit(main())
