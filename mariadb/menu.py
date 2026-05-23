import sys
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

# Configura aquí tu cadena de conexión (usando el usuario root o uno con permisos para crear BD)
DATABASE_URL = "mysql+pymysql://root:tu_password_super_seguro@localhost:3306/"
# Nota: Dejamos el final de la URL vacío (sin especificar BD) para poder listar y crear BDs libremente.

try:
    engine = create_engine(DATABASE_URL)
    # Validamos conexión inicial
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
except Exception as e:
    print(f"❌ Error de configuración o conexión: {e}")
    sys.exit(1)

def ejecutar_consulta(query_string, tomar_input=False):
    """Función auxiliar para ejecutar SQL de forma segura y mostrar resultados"""
    try:
        with engine.connect() as conn:
            # En SQLAlchemy, las operaciones de escritura necesitan un commit explícito
            conn.execute(text("SET Autocommit=1")) 
            
            result = conn.execute(text(query_string))
            
            # Si la consulta devuelve filas (como un SELECT o SHOW)
            if result.returns_rows:
                rows = result.fetchall()
                if not rows:
                    print("\n[Resultado]: La consulta no devolvió filas.")
                else:
                    print("\n--- RESULTADOS ---")
                    # Imprimir nombres de columnas
                    print(" | ".join(result.keys()))
                    print("-" * 30)
                    for row in rows:
                        print(" | ".join(str(item) for item in row))
                    print("-" * 30)
            else:
                print("\n✅ Consulta ejecutada correctamente (sin filas devueltas).")
    except SQLAlchemyError as e:
        print(f"\n❌ Error de SQL: {e}")

def menu():
    while True:
        print("\n" + "="*40)
        print("🛠️  MENU DE CONTROL MARIADB (DOCKER) 🛠️")
        print("="*40)
        print("1. Listar todas las Bases de Datos")
        print("2. Crear una nueva Base de Datos")
        print("3. Seleccionar BD y Listar sus Tablas")
        print("4. Seleccionar BD y Crear una Tabla de prueba")
        print("5. 🔍 Consola de depuración (Meter SQL propio)")
        print("6. Salir")
        print("="*40)
        
        opcion = input("Elige una opción (1-6): ").strip()
        
        if opcion == "1":
            print("\n📚 Listando bases de datos...")
            ejecutar_consulta("SHOW DATABASES;")
            
        elif opcion == "2":
            nombre_bd = input("\n📝 Nombre de la nueva Base de Datos: ").strip()
            if nombre_bd:
                ejecutar_consulta(f"CREATE DATABASE {nombre_bd};")
                
        elif opcion == "3":
            nombre_bd = input("\n🔌 ¿De qué Base de Datos quieres ver las tablas?: ").strip()
            if nombre_bd:
                print(f"\n📋 Tablas en '{nombre_bd}':")
                ejecutar_consulta(f"SHOW TABLES FROM {nombre_bd};")
                
        elif opcion == "4":
            nombre_bd = input("\n🔌 ¿En qué Base de Datos quieres crear la tabla?: ").strip()
            if nombre_bd:
                tabla = input("📝 Nombre de la tabla (ej. usuarios): ").strip()
                # Una tabla sencilla de prueba con ID y Nombre
                query = f"""
                CREATE TABLE {nombre_bd}.{tabla} (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nombre VARCHAR(100) NOT NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
                ejecutar_consulta(query)
                
        elif opcion == "5":
            print("\n" + f"{"-"*20} MODO DEBUG {"-"*20}")
            print("Escribe cualquier comando SQL (SELECT, INSERT, etc.).")
            print("Para usar una BD específica, recuerda anteponerla (ej: `SELECT * FROM mi_bd.mi_tabla`).")
            print("Escribe 'salir' para volver al menú principal.")
            
            while True:
                user_sql = input("\nmariadb> ").strip()
                if user_sql.lower() == 'salir':
                    break
                if user_sql:
                    ejecutar_consulta(user_sql)
                    
        elif opcion == "6":
            print("\n👋 ¡Hasta luego!")
            break
        else:
            print("\n❌ Opción no válida. Intenta de nuevo.")

if __name__ == "__main__":
    menu()