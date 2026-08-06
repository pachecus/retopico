import os
import subprocess
import gzip
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .database import (
    DB_USER, DB_PASSWORD, DB_HOST, DB_PORT, DB_NAME, DB_NAME_FROZEN, check_connection,
)

# Los menús imprimen emojis. En Windows, cuando la salida se redirige a un
# archivo o a otro proceso, Python usa cp1252 y cualquier emoji corta el
# programa con UnicodeEncodeError.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

check_connection()

# ============================================================
# CONFIGURACIÓN
# ============================================================
# Por defecto, al lado de este archivo. Se resuelve contra la ubicación del
# módulo y no contra el directorio actual, para que apunte siempre al mismo
# lugar sin importar desde dónde se lo invoque.
_BACKUP_DIR_DEFAULT = Path(__file__).resolve().parent / "backups"
BACKUP_DIR       = Path(os.getenv('BACKUP_DIR') or _BACKUP_DIR_DEFAULT)
DOCKER_CONTAINER = os.getenv('DOCKER_CONTAINER')   # ej: "mariadb"


# ============================================================
# MODO DE EJECUCIÓN: DOCKER o LOCAL
# ============================================================
# · Si DOCKER_CONTAINER está definido en el .env, los comandos
#   mysqldump/mysql se lanzan dentro del contenedor via docker exec.
# · Si no, se buscan los binarios localmente (PATH o MYSQL_BIN_DIR).

_RUTAS_LOCALES = [
    "/usr/bin", "/usr/local/bin", "/usr/sbin",
    "/usr/local/mysql/bin",
    "C:/xampp/mariadb/bin",
    "C:/xampp/mysql/bin",
    "/opt/lampp/bin",
    "C:/Program Files/MariaDB/bin",
    "C:/Program Files/MariaDB 10.11/bin",
    "C:/Program Files/MariaDB 10.6/bin",
    "C:/Program Files/MySQL/MySQL Server 8.0/bin",
    "/Applications/MAMP/Library/bin",
    "/opt/homebrew/opt/mysql/bin",
    "/opt/homebrew/opt/mariadb/bin",
    "/opt/homebrew/bin",
]


def _resolver_binario_local(nombre: str) -> str | None:
    """Busca un binario MySQL/MariaDB en PATH, MYSQL_BIN_DIR y rutas conocidas."""
    ruta = shutil.which(nombre)
    if ruta:
        return ruta
    bin_dir = os.getenv('MYSQL_BIN_DIR')
    if bin_dir:
        c = Path(bin_dir) / nombre
        if c.exists():
            return str(c)
    for d in _RUTAS_LOCALES:
        c = Path(d) / nombre
        if c.exists():
            return str(c)
    return None


def _cmd_dump() -> list[str]:
    """Devuelve el comando base para mysqldump (docker o local).
    mariadb:latest usa 'mariadb-dump'; versiones viejas usan 'mysqldump'.
    Prueba ambos automáticamente.
    """
    if DOCKER_CONTAINER:
        if not shutil.which("docker"):
            print("  ❌ 'docker' no está en el PATH.")
            raise FileNotFoundError("docker")
        # Detectar qué binario existe en el contenedor
        for binario in ("mariadb-dump", "mysqldump"):
            check = subprocess.run(
                ["docker", "exec", DOCKER_CONTAINER, "which", binario],
                capture_output=True, text=True
            )
            if check.returncode == 0 and check.stdout.strip():
                print(f"  🔍 Binario detectado: {check.stdout.strip()}")
                return ["docker", "exec", "-i", DOCKER_CONTAINER, binario]
        print("  ❌ No se encontró 'mariadb-dump' ni 'mysqldump' dentro del contenedor.")
        raise FileNotFoundError("mariadb-dump / mysqldump")

    ruta = _resolver_binario_local("mysqldump")
    if not ruta:
        print("  ❌ No se encontró 'mysqldump'. Opciones:")
        print("     · Docker: agregá  DOCKER_CONTAINER=<nombre_contenedor>  al .env")
        print("     · Local:  agregá  MYSQL_BIN_DIR=<ruta/bin>              al .env")
        raise FileNotFoundError("mysqldump")
    return [ruta]


def _cmd_mysql() -> list[str]:
    """Devuelve el comando base para mysql (docker o local).
    mariadb:latest usa 'mariadb'; versiones viejas usan 'mysql'.
    Prueba ambos automáticamente.
    """
    if DOCKER_CONTAINER:
        if not shutil.which("docker"):
            print("  ❌ 'docker' no está en el PATH.")
            raise FileNotFoundError("docker")
        for binario in ("mariadb", "mysql"):
            check = subprocess.run(
                ["docker", "exec", DOCKER_CONTAINER, "which", binario],
                capture_output=True, text=True
            )
            if check.returncode == 0 and check.stdout.strip():
                print(f"  🔍 Binario detectado: {check.stdout.strip()}")
                return ["docker", "exec", "-i", DOCKER_CONTAINER, binario]
        print("  ❌ No se encontró 'mariadb' ni 'mysql' dentro del contenedor.")
        raise FileNotFoundError("mariadb / mysql")

    ruta = _resolver_binario_local("mysql")
    if not ruta:
        print("  ❌ No se encontró 'mysql'. Opciones:")
        print("     · Docker: agregá  DOCKER_CONTAINER=<nombre_contenedor>  al .env")
        print("     · Local:  agregá  MYSQL_BIN_DIR=<ruta/bin>              al .env")
        raise FileNotFoundError("mysql")
    return [ruta]


# ============================================================
# HELPERS
# ============================================================

def _asegurar_directorio():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def _timestamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _listar_backups() -> list[Path]:
    _asegurar_directorio()
    return sorted(
        [p for p in BACKUP_DIR.iterdir() if p.suffix in ('.sql', '.gz')],
        key=lambda p: p.stat().st_mtime,
        reverse=True
    )


def _elegir(prompt, opciones: list) -> str | None:
    for i, op in enumerate(opciones, 1):
        print(f"  {i}. {op}")
    raw = input(f"\n{prompt} (0 para cancelar): ").strip()
    if raw == "0" or not raw:
        return None
    try:
        idx = int(raw) - 1
        if 0 <= idx < len(opciones):
            return opciones[idx]
    except ValueError:
        pass
    print("  Opción inválida.")
    return None


def _tamaño_legible(bytes_: int) -> str:
    for unidad in ('B', 'KB', 'MB', 'GB'):
        if bytes_ < 1024:
            return f"{bytes_:.1f} {unidad}"
        bytes_ /= 1024
    return f"{bytes_:.1f} TB"


def _modo_str() -> str:
    return f"docker exec {DOCKER_CONTAINER}" if DOCKER_CONTAINER else "local"


def _flags_conexion() -> list[str]:
    """Flags de conexión para el cliente de MariaDB.

    En modo docker el comando corre *dentro* del contenedor, donde la base
    escucha en su puerto interno (3306). DB_HOST/DB_PORT describen cómo se la
    ve desde afuera, así que ahí no aplican: pasarlos rompe el backup apenas
    el puerto publicado no coincida con el interno.
    """
    flags = [f"--user={DB_USER}", f"--password={DB_PASSWORD}"]
    if not DOCKER_CONTAINER:
        flags += [f"--host={DB_HOST}", f"--port={DB_PORT}"]
    return flags


# ============================================================
# OPERACIONES DE BACKUP
# ============================================================

def op_generar_backup():
    """Genera un backup completo con mysqldump y lo guarda (opcionalmente comprimido)."""
    print("\n💾  GENERAR BACKUP")
    print(f"     Modo: {_modo_str()}")

    comprimir  = input("  ¿Comprimir con gzip? [s/N]: ").strip().lower() == 's'
    descripcion = input("  Descripción corta (opcional, Enter para omitir): ").strip()

    _asegurar_directorio()
    nombre_base = f"backup_{DB_NAME}_{_timestamp()}"
    if descripcion:
        desc_safe = "".join(c if c.isalnum() or c in '-_' else '_' for c in descripcion)
        nombre_base += f"_{desc_safe}"

    ruta_sql = BACKUP_DIR / f"{nombre_base}.sql"

    print(f"\n  ⏳ Ejecutando mysqldump...")
    try:
        cmd = _cmd_dump() + _flags_conexion() + [
            "--single-transaction",
            "--routines",
            "--triggers",
            "--add-drop-database",
            "--databases", DB_NAME,
        ]

        print(f"  🔧 Comando: {' '.join(cmd)}\n")

        # text=False para evitar problemas de encoding en Windows (cp1252 vs UTF-8)
        resultado = subprocess.run(cmd, capture_output=True)

        # Mostrar stderr siempre (warnings de password, errores de conexión, etc.)
        stderr_txt = resultado.stderr.decode('utf-8', errors='replace').strip()
        if stderr_txt:
            print(f"  ⚠️  stderr:\n{stderr_txt}\n")

        if resultado.returncode != 0:
            print(f"  ❌ mysqldump falló (código {resultado.returncode})")
            ruta_sql.unlink(missing_ok=True)
            return

        with open(ruta_sql, 'wb') as f:
            f.write(resultado.stdout)

        if comprimir:
            ruta_gz = BACKUP_DIR / f"{nombre_base}.sql.gz"
            print(f"  🗜️  Comprimiendo...")
            with open(ruta_sql, 'rb') as f_in, gzip.open(ruta_gz, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)
            ruta_sql.unlink()
            ruta_final = ruta_gz
        else:
            ruta_final = ruta_sql

        tamaño = _tamaño_legible(ruta_final.stat().st_size)
        print(f"\n  ✅ Backup generado exitosamente:")
        print(f"     📄 Archivo : {ruta_final.name}")
        print(f"     📁 Ruta    : {ruta_final.resolve()}")
        print(f"     ⚖️  Tamaño  : {tamaño}")

    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"  ❌ Error inesperado: {e}")


def op_cargar_backup():
    """Lista los backups disponibles y restaura el elegido."""
    print("\n📂  CARGAR BACKUP")
    print(f"     Modo: {_modo_str()}")

    archivos = _listar_backups()
    if not archivos:
        print(f"  No se encontraron backups en: {BACKUP_DIR.resolve()}")
        return

    print(f"\n  Directorio: {BACKUP_DIR.resolve()}\n")
    print(f"  {'#':<4} {'Archivo':<55} {'Tamaño':>10}  {'Fecha'}")
    print(f"  {'─'*4} {'─'*55} {'─'*10}  {'─'*19}")
    for i, p in enumerate(archivos, 1):
        stat = p.stat()
        fecha = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        tamaño = _tamaño_legible(stat.st_size)
        print(f"  {i:<4} {p.name:<55} {tamaño:>10}  {fecha}")

    nombres = [p.name for p in archivos]
    eleccion = _elegir("\n  Elegí un backup para restaurar", nombres)
    if eleccion is None:
        return

    ruta = archivos[nombres.index(eleccion)]

    print(f"\n  ⚠️  ADVERTENCIA: Esto reemplazará '{DB_NAME}' con el contenido del backup.")
    confirmar = input(f"  ¿Confirmar restauración de '{ruta.name}'? [s/N]: ").strip().lower()
    if confirmar != 's':
        print("  Operación cancelada.")
        return

    print(f"\n  ⏳ Restaurando backup...")
    try:
        # DB_NAME va explícito: los dumps de solo datos (--no-create-info, sin
        # --databases) no traen sentencia USE, así que sin esto el restore
        # falla con "No database selected". Los backups completos sí la traen,
        # apuntando a esta misma base, así que no hay conflicto.
        cmd = _cmd_mysql() + _flags_conexion() + [DB_NAME]

        print(f"  🔧 Comando: {' '.join(cmd)}\n")

        if ruta.suffix == '.gz':
            with gzip.open(ruta, 'rb') as f_in:
                resultado = subprocess.run(cmd, input=f_in.read(), capture_output=True)
        else:
            with open(ruta, 'rb') as f_in:
                resultado = subprocess.run(cmd, stdin=f_in, capture_output=True)

        stderr_txt = resultado.stderr.decode('utf-8', errors='replace').strip()
        if stderr_txt:
            print(f"  ⚠️  stderr:\n{stderr_txt}\n")

        if resultado.returncode != 0:
            print(f"  ❌ Error al restaurar (código {resultado.returncode})")
            return

        print(f"\n  ✅ Backup restaurado exitosamente desde '{ruta.name}'.")

    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"  ❌ Error inesperado: {e}")


def op_listar_backups():
    """Muestra todos los backups disponibles."""
    print("\n📋  BACKUPS DISPONIBLES")

    archivos = _listar_backups()
    if not archivos:
        print(f"\n  No se encontraron backups en: {BACKUP_DIR.resolve()}")
        return

    print(f"\n  Directorio: {BACKUP_DIR.resolve()}\n")
    print(f"  {'#':<4} {'Archivo':<55} {'Tamaño':>10}  {'Fecha'}")
    print(f"  {'─'*4} {'─'*55} {'─'*10}  {'─'*19}")
    for i, p in enumerate(archivos, 1):
        stat = p.stat()
        fecha = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        tamaño = _tamaño_legible(stat.st_size)
        print(f"  {i:<4} {p.name:<55} {tamaño:>10}  {fecha}")
    print(f"\n  Total: {len(archivos)} backup(s)\n")


def op_eliminar_backup():
    """Elimina un backup seleccionado."""
    print("\n🗑️   ELIMINAR BACKUP")

    archivos = _listar_backups()
    if not archivos:
        print(f"  No se encontraron backups en: {BACKUP_DIR.resolve()}")
        return

    nombres = [p.name for p in archivos]
    eleccion = _elegir("Elegí un backup para eliminar", nombres)
    if eleccion is None:
        return

    ruta = archivos[nombres.index(eleccion)]
    confirmar = input(f"\n  ¿Eliminar '{ruta.name}'? [s/N]: ").strip().lower()
    if confirmar != 's':
        print("  Operación cancelada.")
        return

    ruta.unlink()
    print(f"  ✅ '{ruta.name}' eliminado.")


def op_congelar():
    """Copia la base viva sobre la congelada, para dejar el corpus quieto."""
    print("\n❄️   CONGELAR CORPUS")
    print(f"     Origen  : {DB_NAME} (viva)")
    print(f"     Destino : {DB_NAME_FROZEN} (congelada)")
    print(f"     Modo    : {_modo_str()}")

    print(f"\n  ⚠️  Esto REEMPLAZA todo el contenido de '{DB_NAME_FROZEN}',")
    print("      incluidos los resultados de experimentos que haya ahí")
    print("      (run, dynamic_topics, message_dt, message_versions).")
    if input(f"\n  Escribí '{DB_NAME_FROZEN}' para confirmar: ").strip() != DB_NAME_FROZEN:
        print("  Operación cancelada.")
        return

    try:
        cmd_dump = _cmd_dump() + _flags_conexion() + [
            "--single-transaction",
            "--routines",
            "--triggers",
            "--add-drop-table",
            DB_NAME,
        ]
        cmd_load = _cmd_mysql() + _flags_conexion() + [DB_NAME_FROZEN]

        print("\n  ⏳ Copiando (puede tardar varios minutos)...")
        dump = subprocess.run(cmd_dump, capture_output=True)
        err = dump.stderr.decode("utf-8", errors="replace").strip()
        if err:
            print(f"  ⚠️  stderr del dump:\n{err}\n")
        if dump.returncode != 0:
            print(f"  ❌ Falló el dump de '{DB_NAME}' (código {dump.returncode})")
            return

        carga = subprocess.run(cmd_load, input=dump.stdout, capture_output=True)
        err = carga.stderr.decode("utf-8", errors="replace").strip()
        if err:
            print(f"  ⚠️  stderr de la carga:\n{err}\n")
        if carga.returncode != 0:
            print(f"  ❌ Falló la carga en '{DB_NAME_FROZEN}' (código {carga.returncode})")
            return

        print(f"\n  ✅ '{DB_NAME_FROZEN}' quedó con una copia de '{DB_NAME}'.")
        print("     Corré `alembic upgrade head` contra la congelada si más")
        print("     adelante aparecen migraciones nuevas.")

    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"  ❌ Error inesperado: {e}")


# ============================================================
# MENÚ PRINCIPAL
# ============================================================

OPCIONES = [
    ("💾  Generar backup",           op_generar_backup),
    ("📂  Cargar / restaurar backup", op_cargar_backup),
    ("📋  Listar backups",            op_listar_backups),
    ("🗑️   Eliminar backup",          op_eliminar_backup),
    ("❄️   Congelar corpus (viva → congelada)", op_congelar),
    ("👋  Salir",                     None),
]


def menu():
    while True:
        modo = _modo_str()
        print("\n" + "="*45)
        print("   social_media_db — GESTIÓN DE BACKUPS")
        print(f"   Modo: {modo}")
        print("="*45)
        for i, (label, _) in enumerate(OPCIONES, 1):
            print(f"  {i}. {label}")
        print("="*45)

        raw = input("Opción: ").strip()
        try:
            idx = int(raw) - 1
            if not (0 <= idx < len(OPCIONES)):
                raise ValueError
        except ValueError:
            print("\n❌ Opción no válida.")
            continue

        label, fn = OPCIONES[idx]
        if fn is None:
            print("\n👋 ¡Hasta luego!")
            break
        fn()


if __name__ == "__main__":
    menu()
