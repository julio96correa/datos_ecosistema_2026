"""
SNIES Bases Consolidadas — Scraper
===================================
Descarga todos los archivos XLS/XLSX del portal SNIES del Ministerio de Educación Nacional.
Excluye: Docentes y Administrativos.
Organiza en carpetas por tipo de perfil y renombra los archivos según el texto del enlace.

Uso:
    pip install requests beautifulsoup4
    python snies_scraper.py

    Opcional — reanudar descargas o cambiar carpeta destino:
    python snies_scraper.py --output ./datos_snies
"""

import csv
import re
import sys
import time
import argparse
import unicodedata
from pathlib import Path
from urllib.parse import urljoin

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    print("❌  Dependencias faltantes. Instala con:\n    pip install requests beautifulsoup4")
    sys.exit(1)

# ─── Configuración ────────────────────────────────────────────────────────────

URL_BASE = "https://snies.mineducacion.gov.co"
URL_PAGINA = f"{URL_BASE}/portal/ESTADISTICAS/Bases-consolidadas/"

# Palabras clave de los perfiles que se EXCLUYEN (sin tildes, minúsculas)
EXCLUIR = {"docentes", "administrativos"}

# Mapeo de texto de enlace → nombre de carpeta
CARPETAS = {
    "matriculados en primer curso": "Estudiantes_Matriculados_Primer_Curso",
    "matriculados":                  "Estudiantes_Matriculados",
    "admitidos":                     "Estudiantes_Admitidos",
    "inscritos":                     "Estudiantes_Inscritos",
    "graduados":                     "Estudiantes_Graduados",
    "metadatos":                     "Metadatos",
}

DELAY_ENTRE_DESCARGAS = 1.5   # segundos entre requests (cortesía al servidor)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; SNIESScraper/1.0; "
        "+https://datos.gov.co)"
    )
}

# ─── Utilidades ───────────────────────────────────────────────────────────────

def normalizar(texto: str) -> str:
    """Quita tildes y pasa a minúsculas para comparaciones robustas."""
    nfkd = unicodedata.normalize("NFKD", texto)
    sin_tildes = "".join(c for c in nfkd if not unicodedata.combining(c))
    return sin_tildes.lower().strip()


def nombre_archivo_seguro(texto: str, extension: str) -> str:
    """Convierte el texto del enlace en un nombre de archivo válido."""
    texto = texto.strip()
    # Reemplaza caracteres no válidos en nombres de archivo
    texto = re.sub(r'[\\/:*?"<>|]', "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return f"{texto}{extension}"


def detectar_carpeta(texto_norm: str) -> str:
    """Devuelve el nombre de carpeta basándose en el texto del enlace."""
    # El orden importa: "matriculados en primer curso" debe ir antes que "matriculados"
    for clave, carpeta in CARPETAS.items():
        if clave in texto_norm:
            return carpeta
    return "Otros"


def es_excluido(texto_norm: str) -> bool:
    """Retorna True si el archivo corresponde a un perfil excluido."""
    for excluir in EXCLUIR:
        if excluir in texto_norm:
            return True
    return False


# ─── Scraping ─────────────────────────────────────────────────────────────────

def obtener_enlaces(session: requests.Session) -> list[dict]:
    """
    Descarga la página y extrae todos los enlaces a archivos .xlsx/.xlsb.
    Retorna lista de dicts con: texto, url, extension.
    """
    print(f"🌐  Consultando: {URL_PAGINA}")
    resp = session.get(URL_PAGINA, headers=HEADERS, timeout=30)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    enlaces = []

    for a in soup.find_all("a", href=True):
        href = a["href"]
        # Solo archivos Excel
        if not re.search(r"\.(xlsx|xlsb|xls)$", href, re.IGNORECASE):
            continue

        texto = a.get_text(strip=True)
        # Algunos enlaces tienen el texto en el atributo title
        if not texto:
            texto = a.get("title", "").replace("Ir a ", "").strip()

        if not texto:
            continue

        # URL absoluta
        if href.startswith("http"):
            url = href
        else:
            url = urljoin(URL_BASE + "/1778/", href)

        ext = re.search(r"\.(xlsx|xlsb|xls)$", href, re.IGNORECASE).group(0).lower()
        enlaces.append({"texto": texto, "url": url, "extension": ext})

    return enlaces


def clasificar_enlaces(enlaces: list[dict]) -> tuple[list, list]:
    """
    Separa los enlaces en:
      - a_descargar: los que no son Docentes ni Administrativos
      - excluidos:   Docentes y Administrativos
    """
    a_descargar = []
    excluidos = []

    for e in enlaces:
        norm = normalizar(e["texto"])
        if es_excluido(norm):
            excluidos.append(e)
        else:
            a_descargar.append(e)

    return a_descargar, excluidos


# ─── Descarga ─────────────────────────────────────────────────────────────────

def descargar_archivo(
    session: requests.Session,
    url: str,
    destino: Path,
) -> tuple[bool, str | None]:
    """
    Descarga un archivo si no existe ya.
    Retorna (True, None) si exitoso, (False, razón) si falla.
    """
    if destino.exists():
        print(f"  ⏭️  Ya existe, omitiendo: {destino.name}")
        return True, None

    try:
        resp = session.get(url, headers=HEADERS, timeout=60, stream=True)
        resp.raise_for_status()

        destino.parent.mkdir(parents=True, exist_ok=True)
        with open(destino, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)

        kb = destino.stat().st_size / 1024
        print(f"  ✅  {destino.name}  ({kb:,.0f} KB)")
        return True, None

    except requests.HTTPError as e:
        codigo = e.response.status_code if e.response is not None else "?"
        razon = f"HTTP {codigo}"
        if codigo == 404:
            print(f"  ❌  Enlace roto (404) — archivo no encontrado en el servidor: {url}")
        else:
            print(f"  ❌  Error HTTP {codigo} descargando {url}: {e}")
        return False, razon

    except requests.RequestException as e:
        print(f"  ❌  Error de red descargando {url}: {e}")
        return False, "Error de red"


# ─── Main ─────────────────────────────────────────────────────────────────────

def main(carpeta_raiz: Path) -> None:
    carpeta_raiz.mkdir(parents=True, exist_ok=True)

    session = requests.Session()

    # 1. Obtener todos los enlaces
    todos_los_enlaces = obtener_enlaces(session)

    # 2. Clasificar
    a_descargar, excluidos = clasificar_enlaces(todos_los_enlaces)

    total = len(todos_los_enlaces)
    total_descarga = len(a_descargar)
    total_excluidos = len(excluidos)

    print()
    print("=" * 60)
    print(f"  📊  RESUMEN DE ARCHIVOS ENCONTRADOS")
    print("=" * 60)
    print(f"  Total archivos XLS en la página : {total}")
    print(f"  Para descargar                  : {total_descarga}")
    print(f"  Excluidos (Docentes/Admins)     : {total_excluidos}")
    print("=" * 60)
    print()

    # 3. Mostrar lo que se excluye
    if excluidos:
        print("🚫  Archivos EXCLUIDOS (no se descargarán):")
        for e in excluidos:
            print(f"    - {e['texto']}")
        print()

    # 4. Descargar
    print(f"📥  Iniciando descarga de {total_descarga} archivos en: {carpeta_raiz.resolve()}")
    print()

    exitosos = 0
    lista_fallidos: list[dict] = []
    carpetas_usadas: set[str] = set()

    for i, enlace in enumerate(a_descargar, 1):
        texto = enlace["texto"]
        url = enlace["url"]
        ext = enlace["extension"]
        norm = normalizar(texto)

        carpeta_nombre = detectar_carpeta(norm)
        carpetas_usadas.add(carpeta_nombre)
        carpeta_destino = carpeta_raiz / carpeta_nombre

        nombre = nombre_archivo_seguro(texto, ext)
        ruta_destino = carpeta_destino / nombre

        print(f"[{i:02d}/{total_descarga:02d}] 📂 {carpeta_nombre}")
        print(f"         📄 {nombre}")

        ok, razon = descargar_archivo(session, url, ruta_destino)
        if ok:
            exitosos += 1
        else:
            lista_fallidos.append({"nombre": nombre, "carpeta": carpeta_nombre, "url": url, "razon": razon})

        if i < total_descarga:
            time.sleep(DELAY_ENTRE_DESCARGAS)

    # 5. Guardar fallidos.csv
    if lista_fallidos:
        csv_path = carpeta_raiz / "fallidos.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["nombre", "carpeta", "url", "razon"])
            writer.writeheader()
            writer.writerows(lista_fallidos)
        print(f"\n  ⚠️  Se guardaron {len(lista_fallidos)} fallo(s) en: {csv_path}")

    # 6. Resumen final
    fallidos_404 = sum(1 for x in lista_fallidos if x["razon"] == "HTTP 404")
    fallidos_otros = len(lista_fallidos) - fallidos_404

    print()
    print("=" * 60)
    print("  ✅  DESCARGA COMPLETADA")
    print("=" * 60)
    print(f"  Exitosos          : {exitosos}")
    print(f"  Fallidos (404)    : {fallidos_404}  ← enlace roto en la fuente")
    print(f"  Fallidos (otros)  : {fallidos_otros}  ← reintentables")
    print()
    print("  📁  Carpetas creadas:")
    for c in sorted(carpetas_usadas):
        ruta = carpeta_raiz / c
        archivos = list(ruta.glob("*")) if ruta.exists() else []
        print(f"    {c}/  ({len(archivos)} archivos)")
    print()
    print(f"  📍 Ubicación: {carpeta_raiz.resolve()}")
    print("=" * 60)


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Scraper SNIES — Bases Consolidadas MEN Colombia"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("./datos_snies"),
        help="Carpeta raíz donde guardar los archivos (default: ./datos_snies)",
    )
    args = parser.parse_args()

    main(args.output)
