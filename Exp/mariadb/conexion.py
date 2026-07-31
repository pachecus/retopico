from sqlalchemy import create_engine, text

# Tu cadena de conexión formateada como URL
# (Usa 'localhost' para local, o 'db' si estás en la red de Docker)
DATABASE_URL = "mysql+pymysql://mi_usuario_python:mi_password_usuario@localhost:3306/mi_base_de_datos"

# Creamos el motor de conexión
engine = create_engine(DATABASE_URL)

# Probamos la conexión con una consulta rápida
with engine.connect() as connection:
    result = connection.execute(text("SELECT '¡Conexión exitosa con SQLAlchemy!'"))
    print(result.fetchone()[0])