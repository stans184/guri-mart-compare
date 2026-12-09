"""GitHub 푸시 전 보안 감사.

    python scripts/security_audit.py          # 체크리스트 출력, 실패 항목이 있으면 종료 코드 1

검사 대상은 'git이 추적하거나 새로 추가할 파일'이다 (.gitignore 반영).
아직 git 저장소가 아니면 임시 git 디렉터리로 같은 목록을 계산한다 (프로젝트에 .git을 만들지 않음).
발견한 키 값은 출력하지 않고 앞 4글자 + 길이만 보여준다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SECRET_PATTERNS = [
    ("OpenAI 키(sk-)", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    ("Google API 키(AIza)", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("AWS 액세스 키", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub 토큰", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Private key 블록", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    # KEY/SECRET/TOKEN 변수에 실제 값처럼 보이는 문자열이 대입된 경우
    ("하드코딩된 KEY/SECRET 대입", re.compile(
        r"""(?i)\b[A-Z0-9_]*(?:API_KEY|ACCESS_KEY|SECRET_KEY|SECRET|TOKEN|CERT_ID|SERVICE_KEY)\b\s*[:=]\s*['"]?([A-Za-z0-9/+_\-]{16,})""")),
]
# 예시·테스트에서 쓰는 가짜 값
PLACEHOLDERS = re.compile(r"(?i)your_key_here|example|placeholder|dummy|test|fake|xxxx|<redacted>|\*\*\*")
TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".md", ".html", ".css", ".toml", ".ini", ".txt",
            ".yml", ".yaml", ".cfg", ".example", ".webmanifest", ".svg", ".sh", ".ps1"}


@dataclass
class Check:
    title: str
    ok: bool
    details: list[str] = field(default_factory=list)


def git(*args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          env=env, check=False).stdout


def tracked_files() -> tuple[list[str], str]:
    """(파일 목록, 설명). 저장소면 추적+미추적(무시 제외), 아니면 임시 GIT_DIR로 계산."""
    if (ROOT / ".git").exists():
        files = git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
        return files, "git 저장소: 추적 중 + 새로 추가될 파일"
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_DIR": str(Path(tmp) / "git"), "GIT_WORK_TREE": str(ROOT)}
        subprocess.run(["git", "init", "-q"], cwd=ROOT, env=env, check=False, capture_output=True)
        files = git("ls-files", "--others", "--exclude-standard", env=env).splitlines()
    return files, "git 저장소 아님: 'git add -A' 시 추가될 파일을 임시 GIT_DIR로 계산"


def mask(value: str) -> str:
    return f"{value[:4]}…(len {len(value)})"


def scan_secrets(files: list[str]) -> Check:
    hits = []
    for rel in files:
        p = ROOT / rel
        if p.suffix.lower() not in TEXT_EXT and p.name not in {".gitignore", ".env.example"}:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, pat in SECRET_PATTERNS:
                for m in pat.finditer(line):
                    value = m.group(1) if m.groups() else m.group(0)
                    if PLACEHOLDERS.search(line) or PLACEHOLDERS.search(value):
                        continue
                    if "os.getenv" in line or "os.environ" in line or "re.compile" in line:
                        continue
                    hits.append(f"{rel}:{lineno} {name} {mask(value)}")
    return Check("① 하드코딩된 API 키/시크릿 패턴 없음 (sk-, AIza, ACCESS_KEY, SECRET_KEY …)", not hits, hits)


def check_tracked_sensitive(files: list[str]) -> Check:
    bad = [f for f in files if re.search(r"(^|/)\.env($|\.)", f) and not f.endswith(".env.example")]
    bad += [f for f in files if re.search(r"\.(db|sqlite3?|db-journal|db-wal|db-shm)$", f)]
    bad += [f for f in files if re.search(r"(^|/)(node_modules|dist|__pycache__|\.venv)/", f)]
    bad += [f for f in files if f.endswith(".log")]
    return Check("② .env / *.db / node_modules / dist / 로그가 git에 포함되지 않음", not bad, bad)


def check_gitignore() -> Check:
    text = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").exists() else ""
    need = [".env", ".env.*", "!.env.example", "*.db", "*.sqlite", "__pycache__/", ".venv/", "node_modules/", "dist/", "*.log"]
    missing = [n for n in need if n not in text.splitlines()]
    return Check(".gitignore 필수 항목", not missing, [f"누락: {m}" for m in missing])


def check_frontend_secrets(files: list[str]) -> Check:
    issues = []
    for rel in files:
        if not rel.startswith("frontend/") or not rel.endswith((".ts", ".tsx", ".js", ".html")):
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        if re.search(r"import\.meta\.env\.VITE_", text):
            issues.append(f"{rel}: VITE_* 환경 변수 사용")
        if re.search(r"(?i)(api[_-]?key|secret|authorization)\s*[:=]\s*['\"][^'\"]{8,}", text):
            issues.append(f"{rel}: 키처럼 보이는 문자열")
    for env_file in ROOT.glob("frontend/.env*"):
        if "VITE_" in env_file.read_text(encoding="utf-8", errors="ignore"):
            issues.append(f"{env_file.relative_to(ROOT)}: VITE_* 정의")
    dist = ROOT / "frontend" / "dist"
    if dist.exists():
        for js in dist.rglob("*.js"):
            text = js.read_text(encoding="utf-8", errors="ignore")
            for name, pat in SECRET_PATTERNS[:3]:
                if pat.search(text):
                    issues.append(f"{js.relative_to(ROOT)}: 번들에 {name}")
    return Check("프론트엔드(VITE_*·번들)에 키 없음, 외부 호출은 백엔드에서만", not issues, issues)


def check_xss(files: list[str]) -> Check:
    issues = []
    for rel in files:
        if rel.startswith("frontend/src/") and rel.endswith((".ts", ".tsx")):
            text = (ROOT / rel).read_text(encoding="utf-8")
            if "dangerouslySetInnerHTML" in text:
                issues.append(f"{rel}: dangerouslySetInnerHTML")
            for m in re.finditer(r"<a\b[^>]*>", text, re.S):
                tag = m.group(0)
                if 'target="_blank"' in tag and "noopener" not in tag:
                    issues.append(f"{rel}: target=_blank without noopener")
                if re.search(r"href=\{[^}]*(source_url|\.url)\b", tag) and "safe" not in tag.lower():
                    issues.append(f"{rel}: 검증 안 된 href")
    return Check("XSS: dangerouslySetInnerHTML 없음, 외부 링크는 http(s) 검증 + noopener", not issues, issues)


def check_sql(files: list[str]) -> Check:
    issues = []
    pat = re.compile(r"\.execute(?:many|script)?\(\s*f['\"]|\.execute\([^)]*%\s*\(|\.execute\([^)]*\.format\(")
    for rel in files:
        if rel.startswith("backend/") and rel.endswith(".py"):
            for i, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line):
                    issues.append(f"{rel}:{i}")
    return Check("SQL 인젝션: 쿼리 문자열 포맷팅 없음 (? 바인딩만)", not issues, issues)


def check_cors() -> Check:
    text = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
    issues = []
    if "ALLOWED_ORIGINS" not in text:
        issues.append("ALLOWED_ORIGINS 미사용")
    if re.search(r"allow_origins\s*=\s*\[\s*['\"]\*['\"]", text):
        issues.append("allow_origins에 '*' 하드코딩")
    if "allow_credentials=True" in text:
        issues.append("allow_credentials=True")
    return Check("CORS: ALLOWED_ORIGINS 기반, '*' + credentials 조합 없음", not issues, issues)


def check_config_endpoint() -> Check:
    sys.path.insert(0, str(ROOT / "backend"))
    os.environ.setdefault("PRICES_DB_PATH", str(Path(tempfile.gettempdir()) / "audit_prices.db"))
    issues = []
    try:
        from fastapi.testclient import TestClient

        import api  # noqa: PLC0415

        with TestClient(api.app) as c:
            body = c.get("/api/config").text
        secrets = [os.getenv(k) for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "COUPANG_ACCESS_KEY",
                                           "COUPANG_SECRET_KEY", "CHAMPRICE_API_KEY", "KAMIS_API_KEY")]
        for s in filter(None, secrets):
            if s in body or s[:6] in body:
                issues.append("응답에 키 값(또는 앞자리)이 포함됨")
        if re.search(r"sk-|AIza", body):
            issues.append("응답에 키 형태 문자열")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"검사 실패: {type(exc).__name__}")
    return Check("GET /api/config: 키 값·마스킹 문자열 없이 불리언·모델명만", not issues, issues)


def check_ssrf() -> Check:
    issues = []
    mcp = (ROOT / "backend" / "tools" / "mcp_connectors.py").read_text(encoding="utf-8")
    if "validated_mcp_url" not in mcp:
        issues.append("MCP URL 검증 없음")
    schemas = (ROOT / "backend" / "schemas.py").read_text(encoding="utf-8")
    if re.search(r"(?i)\b(mcp_url|server_url|base_url|endpoint)\b", schemas):
        issues.append("요청 스키마에 URL 입력 필드가 있음")
    return Check("SSRF: MCP·외부 URL은 서버 .env에서만 (요청으로 URL 주입 불가)", not issues, issues)


def check_input_validation() -> Check:
    schemas = (ROOT / "backend" / "schemas.py").read_text(encoding="utf-8")
    ok = "MAX_QUERY_LENGTH = 100" in schemas and "SESSION_ID_PATTERN" in schemas
    return Check("입력 검증: 검색어 100자 제한, session_id 패턴 검증 (Pydantic)", ok,
                 [] if ok else ["schemas.py 검증 규칙 확인 필요"])


def check_error_leak() -> Check:
    text = (ROOT / "backend" / "api.py").read_text(encoding="utf-8")
    issues = []
    if "exception_handler(Exception)" not in text:
        issues.append("전역 예외 핸들러 없음")
    if re.search(r"HTTPException\(\s*500\s*,\s*f[\"'].*\{exc", text):
        issues.append("500 응답에 예외 문자열 포함")
    sec = ROOT / "backend" / "security.py"
    if not sec.exists() or "redact_url" not in sec.read_text(encoding="utf-8"):
        issues.append("URL 마스킹 유틸 없음")
    return Check("에러 응답·로그: 스택/환경 정보 비노출, 인증키 URL·헤더 마스킹", not issues, issues)


def check_seed_privacy() -> Check:
    text = (ROOT / "backend" / "db" / "database.py").read_text(encoding="utf-8")
    issues = []
    if re.search(r"\d{2,3}-\d{3,4}-\d{4}", text):
        issues.append("전화번호 형태")
    if re.search(r"[가-힣]+(시|구)\s*[가-힣]+(동|로|길)\s*\d+", text):
        issues.append("주소 형태")
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        issues.append("이메일 형태")
    return Check("시드 데이터: 실제 주소·개인 정보 없음 ([샘플] 예시만)", not issues, issues)


def main() -> int:
    files, how = tracked_files()
    print(f"검사 대상: {len(files)}개 파일 ({how})\n")
    checks = [
        scan_secrets(files),
        check_tracked_sensitive(files),
        check_gitignore(),
        check_frontend_secrets(files),
        check_config_endpoint(),
        check_error_leak(),
        check_sql(files),
        check_cors(),
        check_ssrf(),
        check_xss(files),
        check_input_validation(),
        check_seed_privacy(),
    ]
    for c in checks:
        print(f"[{'PASS' if c.ok else 'FAIL'}] {c.title}")
        for d in c.details[:20]:
            print(f"        - {d}")
    failed = sum(not c.ok for c in checks)
    print(f"\n결과: {len(checks) - failed}/{len(checks)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
