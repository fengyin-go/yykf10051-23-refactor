"""测试隔离：把数据仓库指到临时文件，避免用例污染开发库。"""
import os
import tempfile

os.environ.setdefault(
    "WORKBENCH_DB",
    os.path.join(tempfile.mkdtemp(prefix="workbench-test-"), "workbench.sqlite3"),
)
