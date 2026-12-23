import base64
import json
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

API_BASE_URL = "https://www.jornalminasgerais.mg.gov.br/api/v1"
USER_AGENT = "Mozilla/5.0 (compatible; BotRICMS-MG-DOE/2.0)"


class BatchAbortError(RuntimeError):
    """Erro crítico (429/403/WAF/CAPTCHA) que exige interromper o lote."""


@dataclass
class DiscoveredEdition:
    edition_number: str
    edition_type: str  # "ordinaria" | "extra"
    section_label: str
    source_url: str
    id_caderno_principal: int = 0


@dataclass
class DateDiscoveryResult:
    target_date: str
    status: str  # "descoberta" | "sem edição"
    editions: list[DiscoveredEdition] = field(default_factory=list)


def unwrap_pdf_bytes(raw: bytes) -> bytes:
    """Extrai PDF puro de resposta direta, envelope PKCS#7/CMS ou saída com aviso PHP prefixado."""
    if raw.startswith(b"%PDF-"):
        return raw

    # Tenta decodificar envelope CMS/PKCS#7 (usado pelo portal em edições 2021–2023)
    if raw[:2] in (b"0\x80", b"0\x82", b"0\x83", b"0\x84"):
        try:
            proc = subprocess.run(
                ["openssl", "cms", "-verify", "-noverify", "-inform", "DER", "-binary"],
                input=raw,
                capture_output=True,
                timeout=30,
            )
            if proc.returncode == 0 and proc.stdout:
                raw = proc.stdout
        except FileNotFoundError:
            pass

    if raw.startswith(b"%PDF-"):
        return raw

    idx = raw.find(b"%PDF-")
    if idx != -1:
        end_idx = raw.rfind(b"%%EOF")
        if end_idx != -1 and end_idx > idx:
            return raw[idx : end_idx + 5]
        return raw[idx:]

    raise RuntimeError(f"Não foi possível extrair PDF válido do payload ({len(raw)} bytes).")


class JornalMgClient:
    """Cliente HTTP puro para a API pública v1 do Jornal Minas Gerais."""

    def __init__(
        self,
        api_base_url: str = API_BASE_URL,
        timeout: int = 45,
        delay_seconds: float = 0.5,
        max_retries: int = 3,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.timeout = timeout
        self.delay_seconds = delay_seconds
        self.max_retries = max_retries
        self._ctx = ssl.create_default_context()
        self._token: Optional[str] = None
        self._calendar_cache: dict[tuple[int, int], list[dict]] = {}

    def _authenticate(self) -> str:
        url = f"{self.api_base_url}/Autenticacao/Autenticar"
        req = urllib.request.Request(
            url,
            data=b"{}",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
            if resp.status in (403, 429):
                raise BatchAbortError(f"HTTP {resp.status} em {url}")
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        token = str(data.get("dados") or "").strip()
        if not token:
            raise RuntimeError("Falha ao obter token anônimo usuarioPortal do Jornal Minas Gerais.")
        self._token = token
        return token

    def _get_json(self, path: str) -> dict:
        if not self._token:
            self._authenticate()
        url = f"{self.api_base_url}/{path.lstrip('/')}"
        last_err: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {self._token}", "User-Agent": USER_AGENT},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                    if resp.status in (403, 429):
                        raise BatchAbortError(f"HTTP {resp.status} em {url}")
                    raw = resp.read().decode("utf-8", errors="replace")
                if self.delay_seconds > 0:
                    time.sleep(self.delay_seconds)
                return json.loads(raw)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 1:
                    self._authenticate()
                    continue
                if exc.code in (403, 429):
                    raise BatchAbortError(f"HTTP {exc.code} em {url}") from exc
                last_err = exc
            except Exception as exc:
                last_err = exc
            if attempt < self.max_retries:
                time.sleep(1.5 * attempt)
        raise RuntimeError(f"Falha após {self.max_retries} tentativas em {url}: {last_err}")

    def ping(self) -> bool:
        data = self._get_json("Edicao/ObterUltimaEdicaoPublicada")
        return bool((data.get("dados") or {}).get("dataPublicacao"))

    def _get_month_calendar(self, year: int, month: int) -> list[dict]:
        key = (year, month)
        if key not in self._calendar_cache:
            data = self._get_json(f"Jornal/ListarEdicoesParaCalendario?MesPublicacao={month}&AnoPublicacao={year}")
            self._calendar_cache[key] = data.get("dados") or []
        return self._calendar_cache[key]

    def discover_date(self, target_date: date) -> DateDiscoveryResult:
        iso_dt = target_date.isoformat()
        cal = self._get_month_calendar(target_date.year, target_date.month)
        editions: list[DiscoveredEdition] = []
        for item in cal:
            pub_raw = str(item.get("dataPublicacao") or "")[:10]
            if pub_raw != iso_dt:
                continue
            cad_id = int(item.get("idCadernoPrincipal") or 0)
            is_extra = bool(item.get("edicaoExtra")) and not bool(item.get("edicaoOrdinaria"))
            ed_type = "extra" if is_extra else "ordinaria"
            ed_num = f"MG_{iso_dt.replace('-', '')}_{cad_id}"
            source_url = f"{self.api_base_url}/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao={iso_dt}"
            editions.append(
                DiscoveredEdition(
                    edition_number=ed_num,
                    edition_type=ed_type,
                    section_label="Diário do Executivo" + (" (Extra)" if is_extra else ""),
                    source_url=source_url,
                    id_caderno_principal=cad_id,
                )
            )
        if not editions:
            return DateDiscoveryResult(target_date=iso_dt, status="sem edição", editions=[])
        return DateDiscoveryResult(target_date=iso_dt, status="descoberta", editions=editions)

    def download_pdf(self, pub_date_iso: str, id_caderno_principal: int = 0) -> bytes:
        data = self._get_json(f"Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao={urllib.parse.quote(pub_date_iso)}")
        dados = data.get("dados") or {}
        arq = dados.get("arquivoCadernoPrincipal") or {}
        b64 = str(arq.get("arquivo") or "").strip()
        if not b64:
            raise RuntimeError(f"API não retornou arquivoCadernoPrincipal para {pub_date_iso} (id={id_caderno_principal}).")
        if "," in b64[:80] and "base64" in b64[:80]:
            b64 = b64.split(",", 1)[1]
        raw = base64.b64decode(b64)
        return unwrap_pdf_bytes(raw)
