"""Resume os HTMLs salvos com --debug: tamanho, <title> e sinais de bloqueio.

Uso: python scripts/resumo_debug.py debug
"""
import re
import sys
from pathlib import Path

SINAIS = ("just a moment", "account-verification", "captcha", "algo deu errado",
          "não é possível acessar", "robot", "__NEXT_DATA__", "application/ld+json")


def main(pasta: str) -> None:
    print("\n== Resumo dos HTMLs")
    for f in sorted(Path(pasta).glob("*.html")):
        html = f.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else "-"
        low = html.lower()
        sinais = [s for s in SINAIS if s.lower() in low]
        print(f"{f.name:40} {len(html):>9} bytes | {title} | {', '.join(sinais) or '-'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "debug")
