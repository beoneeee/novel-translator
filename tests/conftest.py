import os
import tempfile
os.environ["NT_SKIP_DOTENV"] = "1"

# phải đặt trước khi import app.*
os.environ["NT_DATA_DIR"] = tempfile.mkdtemp(prefix="nt-test-")
