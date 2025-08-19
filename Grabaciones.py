import os
import sys
import subprocess
import shutil
import logging
import argparse
import itertools
from pathlib import Path

# 1) Determinar la carpeta base correctamente
if getattr(sys, "frozen", False):
    base_dir = Path(sys.executable).resolve().parent
else:
    base_dir = Path(__file__).resolve().parent

# 2) Configurar logging a consola y a archivo
log_file = base_dir / "grabaciones.log"

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)

file_handler = logging.FileHandler(log_file, encoding="utf-8")
file_handler.setLevel(logging.DEBUG)  # al archivo guardamos TODO

logging.basicConfig(
    level=logging.DEBUG,  # nivel global
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[console_handler, file_handler],
)

# --- Configuración de shares ---
SHARES = {
    "efi": r"\\xxx.xxx.xxx.xxx\Grabaciones_bbva\Site EFI",
    "tmk": r"\\xxx.xxx.xxx.xxx\Grabaciones_bbva\Site TMK",
}

# 3) Montaje manual (solo si el usuario lo acepta)
def mount_share(share_path: str, username: str, password: str):
    logging.info(f"Intentando mapear {share_path} con {username}...")
    cmd = ["net", "use", share_path, password, f"/user:{username}", "/persistent:no"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        logging.error(f"Error al mapear: {r.stderr.strip()}")
        return False
    logging.info("Recurso SMB montado correctamente.")
    return True

# Utilidades: barra y spinner
def progress_bar(current: int, total: int, prefix: str = ""):
    width = 40
    ratio = 0 if total == 0 else current / total
    if ratio > 1: ratio = 1
    filled = int(width * ratio)
    bar = "█" * filled + "░" * (width - filled)
    percent = f"{ratio*100:6.2f}%"
    print(f"\r{prefix} [{bar}] {percent} ({current}/{total})", end="", flush=True)
    if current >= total:
        print()

def spinner_line(text_fn):
    # text_fn() debe devolver la línea a mostrar (str)
    for ch in itertools.cycle("|/-\\"):
        line = text_fn()
        print(f"\r{ch} {line}", end="", flush=True)
        yield  # el caller controla el ritmo (cada iteración avanza un “tick”)

# 4) Cargar la lista de archivos
def load_ids(base_dir: Path) -> list[str]:
    logging.info(f"Carpeta base: {base_dir}")
    candidatos = [
        p for p in base_dir.iterdir()
        if p.is_file() and p.name.lower().startswith("lista_archivos")
    ]
    if not candidatos:
        logging.error("No hallé ningún archivo que empiece por 'lista_archivos' en la carpeta base.")
        sys.exit(1)

    lista_path = candidatos[0]
    logging.info(f"Usando lista: {lista_path.name}")
    with lista_path.open("r", encoding="utf-8") as f:
        files_to_find = [l.strip() for l in f if l.strip()]
    logging.info(f"{len(files_to_find)} IDs cargados desde la lista.")
    return files_to_find

# 5) Búsqueda recursiva en la NAS, escaneando UNA vez y mostrando progreso continuo
def find_files_indexing(root: str, ids: list[str]):
    """
    Recorre el árbol una sola vez, mostrando progreso en vivo:
    - Archivos escaneados
    - Coincidencias encontradas
    Corta cuando encuentra todos los IDs.
    """
    base = Path(root)
    found = {i: None for i in ids}
    pending = set(ids)  # IDs aún no encontrados

    scanned = 0
    matches = 0

    logging.info("Escaneando el share y buscando coincidencias (esto puede tardar)...")
    spin = spinner_line(lambda: f"Escaneados: {scanned:,}  |  Encontrados: {matches}/{len(ids)}")

    try:
        for dirpath, dirnames, filenames in os.walk(base):
            # Opcional: puedes filtrar carpetas si sabes que no aplican
            for fname in filenames:
                scanned += 1
                stem = Path(fname).stem  # nombre sin extensión

                # Checar si alguno de los IDs es prefijo del archivo actual
                # (24 IDs es poco; este loop es barato)
                to_remove = []
                for i in pending:
                    if stem.startswith(i):
                        full_path = str(Path(dirpath) / fname)
                        found[i] = full_path
                        matches += 1
                        logging.debug(f"► Encontrado: {i} → {full_path}")
                        to_remove.append(i)

                for i in to_remove:
                    pending.remove(i)

                # Actualiza spinner cada N archivos para no saturar la consola
                if scanned % 200 == 0:
                    next(spin)

                # Si ya están todos, cortamos
                if not pending:
                    break
            if not pending:
                break
    finally:
        print()  # salto de línea para limpiar spinner

    # Resumen
    ok = sum(1 for v in found.values() if v)
    faltan = len(ids) - ok
    logging.info(f"Búsqueda finalizada: {ok} encontrados, {faltan} faltan. Archivos escaneados: {scanned:,}")
    # Log de faltantes (detallado)
    for i in ids:
        if not found[i]:
            logging.debug(f"► No encontrado: {i}")
    return found

# 6) Copiar a carpeta local 'grabaciones_<site>' con barra de progreso
def copy_to_local(found: dict[str, str], dest_dir: Path):
    logging.info(f"Preparando carpeta destino: {dest_dir}")
    dest_dir.mkdir(exist_ok=True)

    items = list(found.items())
    total = len(items)
    copiados = 0

    for idx, (name, src) in enumerate(items, start=1):
        if src:
            try:
                dst = dest_dir / Path(src).name  # conserva extensión original
                shutil.copy2(src, dst)
                copiados += 1
                logging.debug(f"[COPIADO] {name} → {dst}")
            except Exception as e:
                logging.error(f"[ERROR] al copiar {name}: {e}")
        else:
            logging.debug(f"[NO ENCONTRADO] {name}, no se copia.")

        progress_bar(idx, total, prefix="Copia    ")

    logging.info(f"Copia finalizada: {copiados}/{total} archivos copiados.")

def ask_site() -> str:
    while True:
        print("Selecciona el sitio de descarga:")
        print("  1) BBVA_EFI")
        print("  2) BBVA_TMK")
        choice = input("Opción [1/2]: ").strip()
        if choice == "1":
            return "efi"
        if choice == "2":
            return "tmk"
        print("Opción inválida. Intenta de nuevo.\n")

def main():
    parser = argparse.ArgumentParser(
        description="Descarga grabaciones desde shares BBVA (EFI / TMK)."
    )
    parser.add_argument("--site", choices=["efi", "tmk"], help="Share de origen (efi|tmk).")
    args = parser.parse_args()

    site = args.site or ask_site()
    share_path = SHARES[site]
    logging.info(f"Sitio seleccionado: {site.upper()} → {share_path}")

    # Verificación de acceso; si no existe, ofrecer montarlo
    if not Path(share_path).exists():
        logging.warning(f"La ruta {share_path} no está accesible.")
        resp = input("¿Desea montarla ahora? [s/n]: ").strip().lower()
        if resp == "s":
            username = input("Usuario SMB: ").strip()
            password = input("Contraseña SMB: ").strip()
            if not mount_share(share_path, username, password):
                logging.error("No se pudo montar el recurso. Abortando.")
                sys.exit(1)
        else:
            logging.error("No se montó el recurso. Abortando.")
            sys.exit(1)

    ids = load_ids(base_dir)
    resultados = find_files_indexing(share_path, ids)

    logging.info("=== Resumen búsqueda ===")
    for n, r in resultados.items():
        status = "OK" if r else "FALTA"
        logging.info(f"[{status}] {n} → {r or '—'}")

    local_folder = base_dir / f"grabaciones_{site}"
    copy_to_local(resultados, local_folder)
    logging.info("Proceso finalizado.")

if __name__ == "__main__":
    main()
