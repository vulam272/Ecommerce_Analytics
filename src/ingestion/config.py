"""
config.py — Pipeline Configuration Loader
==========================================

I. MỤC TIÊU
  - Module này chịu trách nhiệm duy nhất: Load và Validate toàn bộ config cho pipeline trước khi bất kỳ bước nào khác chạy.

II. CÁCH HOẠT ĐỘNG
--------------
1. Tự tìm project root bằng cách leo ngược thư mục cho đến khi thấy `.git` hoặc `.project_root` (để tránh hardcode đường dẫn tuyệt đối)
2. Tìm file `.env` tại project root
3. Load các biến môi trường từ `.env`
4. Validate tất cả biến bắt buộc — Báo lỗi rõ ràng nếu thiếu
5. Trả về dict config đã validated - Cache lại để không đọc file nhiều lần

III. CÁCH SỬ DỤNG TRONG CODE
---------
  - Gọi `load_config()` MỘT LẦN tại entry point của pipeline (main.py), lưu kết quả vào biến cục bộ và truyền xuống các module khác:

    # main.py
    from config import load_config

    cfg = load_config()
    project_id = cfg["gcp_project_id"]

  - Không import trực tiếp các biến từ module này (anti-pattern):

    # KHÔNG làm thế này
    from config import GCP_PROJECT_ID   # ← Sai: biến chưa được load khi import

IV. CẤU TRÚC FILE `.env` CẦN CÓ
----------------------------
Xem file `.env.example` tại /docs để biết danh sách đầy đủ.
Các biến BẮT BUỘC được định nghĩa trong `_REQUIRED_ENV`.

"""

from __future__ import annotations

import logging
import os
from typing import TypedDict

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Các biến môi trường BẮT BUỘC phải có trong .env.
# Key   = tên biến môi trường
# Value = mô tả ngắn gọn để hiển thị trong error message khi thiếu
_REQUIRED_ENV: dict[str, str] = {
    "GCP_PROJECT_ID": "Project ID trên Google Cloud Console",
    "DRIVE_ROOT_FOLDER_ID": "ID của folder gốc trên Google Drive",
    "BIGQUERY_DATASET_RAW": "Tên dataset raw trong BigQuery (ví dụ: raw)",
    "BIGQUERY_DATASET_ANALYTICS": "Tên dataset analytics trong BigQuery (ví dụ: analytics)",
}

# Danh sách loại file được pipeline hỗ trợ.
# Dùng tuple (immutable) để tránh bị .append() ngoài ý muốn trong runtime.
# Khi thêm loại file mới → xem hướng dẫn "Thêm nguồn dữ liệu mới" ở README.md.
_SUPPORTED_FILE_TYPES: tuple[str, ...] = ("orders", "customers", "marketers", "ad_accounts", "ads", "campaigns", "ads_insights")

# Tên các marker dùng để nhận diện project root
_ROOT_MARKERS: tuple[str, ...] = (".git", ".project_root")

# Cache — load_config() chỉ đọc file .env một lần duy nhất
_config_cache: PipelineConfig | None = None

# ---------------------------------------------------------------------------
# TypedDict — định nghĩa rõ shape của config dict
# ---------------------------------------------------------------------------


class PipelineConfig(TypedDict):
    """
    Shape của dict trả về từ load_config().

    Dùng TypedDict để IDE có thể autocomplete và type checker (mypy/pyright)
    có thể kiểm tra key typo tại compile time thay vì runtime.

    Ví dụ:
        cfg = load_config()
        cfg["gcp_project_id"]       # ← IDE autocomplete + type check ✓
        cfg["gcp_project_typo"]     # ← mypy báo lỗi ngay ✓
    """

    # Google Cloud Platform
    gcp_project_id: str
    """Project ID trên GCP. Ví dụ: 'my-business-pipeline'"""

    credentials_path: str | None
    """
    Đường dẫn tuyệt đối đến file Service Account JSON.
    None nếu dùng Application Default Credentials (ADC) — thường dùng khi
    chạy trên Cloud Run / Cloud Functions với Workload Identity.
    """

    bq_dataset_raw: str
    """Tên BigQuery dataset chứa dữ liệu nguyên bản. Ví dụ: 'raw'"""

    bq_dataset_analytics: str
    """Tên BigQuery dataset chứa dữ liệu đã transform. Ví dụ: 'analytics'"""

    # Google Drive
    drive_root_folder_id: str
    """
    Google Drive Folder ID của folder gốc chứa new/, processed/, error/.
    Lấy từ URL: drive.google.com/drive/folders/<FOLDER_ID>
    """

    # Notification
    slack_webhook_url: str
    """
    Slack Incoming Webhook URL để gửi alert.
    Chuỗi rỗng ("") nếu không cấu hình — notifier.py tự bỏ qua.
    """

    # Paths
    schema_dir: str
    """
    Đường dẫn tuyệt đối đến thư mục chứa các file schema YAML.
    Luôn là <project_root>/schema — không phụ thuộc vào vị trí file .env.
    """

    # Pipeline behavior
    supported_file_types: tuple[str, ...]
    """
    Danh sách các loại file mà pipeline nhận diện và xử lý.
    Pipeline bỏ qua file trong folder new/ nếu file_type không có trong tuple này.
    """


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def find_project_root(start: str, markers: tuple[str, ...] = _ROOT_MARKERS) -> str:
    """
    Leo ngược thư mục từ `start` cho đến khi tìm thấy một trong các `markers`.

    Dùng để tự động tìm project root mà không cần hardcode đường dẫn tuyệt đối.
    Hoạt động đúng bất kể pipeline được gọi từ thư mục nào.

    Args:
        start:   Thư mục bắt đầu tìm kiếm. Thường là ``os.path.abspath(__file__)``.
        markers: Tên file/folder dùng để nhận diện project root.
                 Mặc định: ``(".git", ".project_root")``.

    Returns:
        Đường dẫn tuyệt đối đến project root.

    Raises:
        FileNotFoundError: Nếu leo đến filesystem root vẫn không tìm thấy marker.
                           Thường xảy ra khi chưa chạy ``git init`` hoặc chưa tạo file ``.project_root`` tại root project.

    Examples:
        >>> root = find_project_root("/home/user/project/pipeline/config.py")
        >>> root
        '/home/user/project'
    """
    current = os.path.abspath(start)

    while True:
        if any(os.path.exists(os.path.join(current, m)) for m in markers):
            log.debug("[config] Project root found: %s", current)
            return current

        parent = os.path.dirname(current)
        if parent == current:
            # Đã leo đến filesystem root (/ hoặc C:\) mà không tìm thấy
            raise FileNotFoundError(
                f"[config] Không tìm thấy project root.\n"
                f"→ Đã tìm từ: {start}\n"
                f"→ Marker cần có: {markers}\n"
                f"→ Hãy chạy 'git init' hoặc tạo file '.project_root' tại thư mục gốc project."
            )
        current = parent


def find_env_file(start: str, env_name: str = ".env") -> str:
    """
    Tìm file ``.env`` tại project root. Báo lỗi rõ ràng nếu không có.

    Args:
        start:    Thư mục bắt đầu tìm kiếm project root.
        env_name: Tên file cần tìm. Mặc định: ``".env"``.

    Returns:
        Đường dẫn tuyệt đối đến file ``.env``.

    Raises:
        FileNotFoundError: Nếu project root không có file ``.env``.
                           Message hướng dẫn tạo file từ ``.env.example``.
    """
    root = find_project_root(start)
    env_path = os.path.join(root, env_name)

    if os.path.isfile(env_path):
        return env_path

    raise FileNotFoundError(
        f"[config] Không tìm thấy file '{env_name}'.\n"
        f"→ Project root: {root}\n"
        f"→ Expected path: {env_path}\n"
        f"→ Hãy tạo file .env tại root project (xem .env.example).\n"
        f"→ Lệnh nhanh: cp .env.example .env"
    )


def _validate_required_env(dotenv_path: str) -> None:
    """
    Kiểm tra tất cả biến trong ``_REQUIRED_ENV`` đã được set và không rỗng.

    Tách ra thành function riêng để dễ test và dễ đọc hơn trong load_config().

    Args:
        dotenv_path: Đường dẫn file .env — chỉ dùng để hiển thị trong error message.

    Raises:
        OSError: Nếu có ít nhất một biến bắt buộc bị thiếu hoặc rỗng.
                 Message liệt kê toàn bộ biến còn thiếu (không dừng ở biến đầu tiên).
    """
    missing = [k for k in _REQUIRED_ENV if not (os.getenv(k) or "").strip()]
    if missing:
        lines = "\n".join(f"       {k}=<{_REQUIRED_ENV[k]}>" for k in missing)
        raise OSError(
            f"\n[config] Pipeline không thể khởi động vì file .env chưa đủ thông tin.\n"
            f"\n  Mở file .env tại: {dotenv_path}"
            f"\n  Điền giá trị cho các dòng sau:\n\n"
            f"{lines}\n"
            f"\n  Sau đó chạy lại pipeline."
        )


def _validate_credentials(creds_path: str) -> None:
    """
    Kiểm tra file Service Account JSON tồn tại tại đường dẫn đã cấu hình.

    Validate sớm tại đây giúp pipeline fail fast với message rõ ràng,
    thay vì crash sâu bên trong google.auth với stack trace khó đọc.

    Args:
        creds_path: Đường dẫn lấy từ biến môi trường
                    ``GOOGLE_APPLICATION_CREDENTIALS``.
                    Bỏ qua nếu rỗng (pipeline dùng ADC).

    Raises:
        FileNotFoundError: Nếu ``creds_path`` không rỗng nhưng file không tồn tại.
    """
    if not creds_path:
        log.debug("[config] GOOGLE_APPLICATION_CREDENTIALS không set — pipeline sẽ dùng Application Default Credentials (ADC).")
        return

    if not os.path.isfile(creds_path):
        raise FileNotFoundError(
            f"[config] File Service Account không tồn tại.\n"
            f"→ Đường dẫn trong .env: {creds_path}\n"
            f"→ Kiểm tra lại GOOGLE_APPLICATION_CREDENTIALS trong file .env.\n"
            f"→ File JSON được tạo tại: Google Cloud Console → IAM → Service Accounts → Keys."
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_config(dotenv_path: str | None = None) -> PipelineConfig:
    """
    Load, validate và trả về toàn bộ config cho pipeline.

    Có cache built-in — gọi nhiều lần trong cùng một process nhưng chỉ đọc file ``.env`` một lần duy nhất. Kết quả trả về là cùng một dict object.

    Thứ tự ưu tiên của biến môi trường (cao → thấp):
        1. Biến đã có trong system environment (Cloud Scheduler, CI/CD, shell export)
        2. Biến trong file ``.env``

    Điều này có nghĩa là khi deploy lên Cloud Run / Cloud Scheduler, các biến được set trực tiếp trên service sẽ được dùng thay vì ``.env``. File ``.env`` chỉ dùng cho môi trường local.

    Args:
        dotenv_path: Đường dẫn tuyệt đối đến file ``.env``.
                     Mặc định ``None`` — tự tìm file ``.env`` tại project root.
                     Thường chỉ truyền giá trị này khi viết test.

    Returns:
        PipelineConfig dict với toàn bộ config đã validated.
        Xem class ``PipelineConfig`` để biết danh sách key đầy đủ.

    Raises:
        FileNotFoundError: Nếu không tìm thấy project root, file ``.env``,
                           hoặc file Service Account JSON.
        OSError:           Nếu có biến môi trường bắt buộc bị thiếu hoặc rỗng.

    Examples:
        Cách dùng chuẩn trong main.py::

            from config import load_config

            cfg = load_config()
            print(cfg["gcp_project_id"])

        Dùng trong test với file .env riêng::

            def test_load_config(tmp_path):
                env_file = tmp_path / ".env"
                env_file.write_text(
                    "GCP_PROJECT_ID=test-project\\n"
                    "DRIVE_ROOT_FOLDER_ID=test-folder\\n"
                    "BIGQUERY_DATASET_RAW=raw\\n"
                    "BIGQUERY_DATASET_ANALYTICS=analytics\\n"
                )
                cfg = load_config(dotenv_path=str(env_file))
                assert cfg["gcp_project_id"] == "test-project"
    """
    global _config_cache
    if _config_cache is not None:
        log.debug("[config] Returning cached config.")
        return _config_cache

    # --- Bước 1: Tìm và load .env ---
    if dotenv_path is None:
        dotenv_path = find_env_file(os.path.abspath(__file__))

    # override=False: system environment được ưu tiên hơn .env
    # → đúng cho production (Cloud Scheduler set env vars trực tiếp trên service)
    # → nếu sửa .env local mà không có tác dụng: unset biến hoặc mở terminal mới
    load_dotenv(dotenv_path, override=False)
    log.info("[config] Loaded .env from: %s", dotenv_path)

    # --- Bước 2: Validate biến bắt buộc ---
    _validate_required_env(dotenv_path)

    # --- Bước 3: Validate credentials file ---
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    _validate_credentials(creds_path)

    # --- Bước 4: Resolve project root (độc lập với vị trí file .env) ---
    root_dir = find_project_root(os.path.abspath(__file__))

    # --- Bước 5: Build và cache config ---
    _config_cache = PipelineConfig(
        # Google Cloud Platform
        gcp_project_id=os.getenv("GCP_PROJECT_ID"),  # type: ignore[arg-type]
        credentials_path=creds_path or None,
        bq_dataset_raw=os.getenv("BIGQUERY_DATASET_RAW"),  # type: ignore[arg-type]
        bq_dataset_analytics=os.getenv("BIGQUERY_DATASET_ANALYTICS"),  # type: ignore[arg-type]
        # Google Drive
        drive_root_folder_id=os.getenv("DRIVE_ROOT_FOLDER_ID"),  # type: ignore[arg-type]
        # Notification
        slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL", ""),
        # Paths — luôn relative so với project root
        schema_dir=os.path.join(root_dir, "schema"),
        # Pipeline behavior
        supported_file_types=_SUPPORTED_FILE_TYPES,
    )

    log.info(
        "[config] Config loaded — project: %s | raw: %s | analytics: %s",
        _config_cache["gcp_project_id"],
        _config_cache["bq_dataset_raw"],
        _config_cache["bq_dataset_analytics"],
    )
    log.debug("[config] schema_dir: %s", _config_cache["schema_dir"])
    log.debug("[config] supported_file_types: %s", _config_cache["supported_file_types"])

    return _config_cache


def reset_config() -> None:
    """
    Xóa cache config. **Chỉ dùng trong unit test.**

    Cho phép mỗi test case gọi ``load_config()`` với file ``.env`` khác nhau
    mà không bị ảnh hưởng bởi cache từ test trước.

    Ví dụ::

        def teardown_function():
            reset_config()   # Dọn cache sau mỗi test
    """
    global _config_cache
    _config_cache = None
    log.debug("[config] Config cache cleared.")


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------

__all__ = ["PipelineConfig", "load_config", "reset_config", "find_project_root", "find_env_file"]
