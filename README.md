# uy-social-topic-modeling
Análisis de tópicos en redes sociales con participación uruguaya mediante técnicas de NLP.

---

## Requisito previo: Microsoft C++ Build Tools

`bitermplus` contiene código compilado en C++, por lo que necesitás tener las **Microsoft C++ Build Tools** instaladas antes de poder instalar las dependencias.

1. Descargalas desde: https://visualstudio.microsoft.com/visual-cpp-build-tools/
2. Ejecutá el instalador.
3. En la pantalla de selección de componentes, marcá **"Desarrollo para el escritorio con C++"**.
4. Instalá y reiniciá la terminal.

---

## Cómo correr el experimento

### 1. Crear el entorno virtual

```powershell
python -m venv .venv
```

### 2. Activarlo

```powershell
.venv\Scripts\activate
```

### 3. Instalar dependencias

```powershell
pip install -r requirements.txt
```

### 4. Configurar la API key

Creá un archivo `.env` en la raíz del proyecto con el siguiente contenido:

```
YT_API_KEY=tu_clave_aqui
```

### 5. Correr el experimento

```powershell
python biterm_experiment.py
```

El script va a extraer comentarios de los últimos 10 videos de cada canal, preprocesarlos y correr el modelo BTM. Los tópicos encontrados se muestran en la terminal al finalizar.