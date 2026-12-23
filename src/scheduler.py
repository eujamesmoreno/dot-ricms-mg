import os
import signal
import sys
import threading
from datetime import datetime, timedelta
from typing import Optional

import config
from src.main import run, setup_logging
from src.reporter import assess_initial_load
from src.storage import StateStorage

_STOP_EVENT = threading.Event()


def _handle_signal(signum: int, _frame) -> None:
    _STOP_EVENT.set()


def _parse_bool(value: str, default: bool) -> bool:
    if not value:
        return default
    return value.strip().lower() in {"1", "true", "yes", "sim", "on"}


def _parse_monitor_time(raw: str) -> tuple[int, int]:
    try:
        hour_str, minute_str = raw.strip().split(":", 1)
        hour, minute = int(hour_str), int(minute_str)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except ValueError:
        pass
    return 7, 0


def _next_run_datetime(now: datetime, hour: int, minute: int) -> datetime:
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def _parse_limit() -> Optional[int]:
    raw = os.getenv("MONITOR_LIMIT", "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
        return val if val > 0 else None
    except ValueError:
        return None


def _run_doe_cycle(logger) -> None:
    if not _parse_bool(os.getenv("DOE_ENABLED", "false"), False):
        return
    try:
        from src.doe.main import run_monitor

        logger.info("Iniciando ciclo DOE-MG (Jornal Minas Gerais)...")
        code = run_monitor(uf=os.getenv("DOE_UF", config.BOT_UF))
        logger.info(f"Ciclo DOE-MG finalizado com código {code}.")
    except Exception as exc:
        logger.exception(f"Erro isolado no ciclo DOE-MG (RICMS preservado): {exc}")


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    logger = setup_logging()
    auto_init = _parse_bool(os.getenv("AUTO_INIT", "true"), True)
    run_on_start = _parse_bool(os.getenv("RUN_ON_START", "true"), True)
    expand_subindices = _parse_bool(os.getenv("EXPAND_SUBINDICES", "true"), True)
    send_daily_email = _parse_bool(os.getenv("SEND_DAILY_EMAIL", "true"), True)
    limit = _parse_limit()
    hour, minute = _parse_monitor_time(os.getenv("MONITOR_TIME", "07:00"))

    logger.info(
        f"Scheduler iniciado | MONITOR_TIME={hour:02d}:{minute:02d} | "
        f"AUTO_INIT={auto_init} | RUN_ON_START={run_on_start} | SEND_DAILY_EMAIL={send_daily_email}"
    )

    storage = StateStorage(config.DB_PATH)
    assessment = assess_initial_load(storage)

    if not assessment.occurred and auto_init:
        logger.info("Carga inicial não detectada. Executando '--init' automaticamente...")
        try:
            run(
                mode="init",
                limit=limit,
                expand_subindices=expand_subindices,
                send_email=send_daily_email,
            )
        except Exception as exc:
            logger.exception(f"Erro inesperado durante carga inicial automática: {exc}")
    elif run_on_start:
        logger.info("Executando verificação/monitoramento inicial na subida do container...")
        try:
            run(mode="monitor", limit=limit, expand_subindices=expand_subindices)
        except Exception as exc:
            logger.exception(f"Erro inesperado no monitoramento inicial: {exc}")

    while not _STOP_EVENT.is_set():
        now = datetime.now()
        next_run = _next_run_datetime(now, hour, minute)
        wait_seconds = max(1.0, (next_run - now).total_seconds())
        logger.info(f"Próxima execução agendada para {next_run.strftime('%Y-%m-%d %H:%M:%S')}.")

        if _STOP_EVENT.wait(timeout=wait_seconds):
            break

        logger.info("Iniciando execução agendada de monitoramento...")
        try:
            run(
                mode="monitor",
                limit=limit,
                expand_subindices=expand_subindices,
                send_email=send_daily_email,
            )
        except Exception as exc:
            logger.exception(f"Erro inesperado na execução agendada: {exc}")

        _run_doe_cycle(logger)

    logger.info("Scheduler encerrado com segurança.")
    sys.exit(0)


if __name__ == "__main__":
    main()
