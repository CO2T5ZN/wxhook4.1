"""打包版网关入口：wxhook-server.exe。

数据目录（logs/：automation.db、send_queue.db、gateway_status.txt 等）由客户端以
WXHOOK_APP_DIR 传入（便携版就是客户端 exe 所在目录）；没传（直接双击运行）就用 exe 所在目录。
静态资源（/docs 的 swagger-ui）从包内 wxhook/static 读取，与数据目录无关。
"""

import os
import sys

if "WXHOOK_APP_DIR" not in os.environ:
    os.environ["WXHOOK_APP_DIR"] = os.path.dirname(os.path.abspath(sys.executable))

from wxhook.server import main

main()
