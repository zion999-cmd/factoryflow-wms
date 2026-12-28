"""兼容旧命令名。部署规则、预览与权限一律使用正式初始化工具。"""
import sys
from system_init import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
