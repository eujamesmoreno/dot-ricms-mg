import os
from pathlib import Path

BASE_URL = "https://www.fazenda.mg.gov.br"
INDEX_URL = f"{BASE_URL}/empresas/legislacao_tributaria/ricms/"

PROJECT_DIR = Path(os.getenv("RICMS_PROJECT_DIR", str(Path(__file__).resolve().parent)))
OUTPUT_DIR = Path(os.getenv("RICMS_OUTPUT_DIR", str(PROJECT_DIR / "output")))
DB_PATH = Path(os.getenv("RICMS_DB_PATH", str(PROJECT_DIR / "data" / "ricms_state.db")))
LOG_DIR = Path(os.getenv("RICMS_LOG_DIR", str(PROJECT_DIR / "logs")))
LOG_PATH = LOG_DIR / "monitor.log"

REQUEST_DELAY_SECONDS = float(os.getenv("RICMS_REQUEST_DELAY", "0.5"))
MAX_RETRIES = int(os.getenv("RICMS_MAX_RETRIES", "3"))
PAGE_TIMEOUT_MS = int(os.getenv("RICMS_PAGE_TIMEOUT_MS", "45000"))

AWS_SES_REGION = os.getenv("AWS_SES_REGION", "sa-east-1")
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
EMAIL_FROM = os.getenv("EMAIL_FROM", "")
REPORT_EMAIL_TO = os.getenv("REPORT_EMAIL_TO", "")
BOT_UF = os.getenv("BOT_UF", "mg")

# Módulo DOE-MG / Jornal Minas Gerais (contrato v2)
DOE_UF = os.getenv("DOE_UF", "mg")
DOE_ENABLED = os.getenv("DOE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "sim", "on"}
DOE_SEND_EMAIL = os.getenv("DOE_SEND_EMAIL", "false").strip().lower() in {"1", "true", "yes", "sim", "on"}
DOE_OUTPUT_DIR = Path(os.getenv("DOE_OUTPUT_DIR", str(OUTPUT_DIR / "doe")))
DOE_DB_PATH = Path(os.getenv("DOE_DB_PATH", str(DB_PATH)))
DOE_BACKFILL_START = os.getenv("DOE_BACKFILL_START", "2021-12-22")
DOE_LOOKBACK_DAYS = int(os.getenv("DOE_LOOKBACK_DAYS", "3"))
