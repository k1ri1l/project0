# общие настройки проекта для пк (mesh) и raspberry pi (meshrp)

# сеть и порты
ROVER_IP = "192.168.1.100"       # ip-адрес raspberry pi в локальной сети
ROVER_PORT = 5000                # tcp-порт для обмена данными с пк
DISCOVERY_PORT = 5005            # udp-порт автопоиска ip в локальной сети
TRANSPORT_MODE = "AUTO"          # режим связи: AUTO, WIFI, LORA

# параметры ssh для удаленного запуска
SSH_USER = "dytt"                # имя пользователя на raspberry pi
SSH_PASS = "raspberry"           # пароль пользователя на raspberry pi
RPI_PROJECT_DIR = "meshrp"       # директория проекта на raspberry pi
VENV_NAME = "venv"               # директория виртуального окружения на raspberry pi

# радиоканал и чанкинг
CHUNK_SIZE = 180                 # максимальный размер чанка для lora (байт)
WIFI_CHUNK_SIZE = 32768          # максимальный размер чанка для wi-fi (байт)
CHUNK_DELAY = 0.6                # задержка между отправкой радио-чанков (сек)

# параметры stm32 и безопасности
STM32_PORT = "/dev/ttyACM0"      # резервный порт stm32
STM32_BAUDRATE = 921600          # скорость обмена по usb с stm32
STOP_DISTANCE_MM = 500           # порог дистанции автостопа (мм)
JSON_SAVE_INTERVAL_S = 5.0       # интервал сохранения кэша датчиков в json (сек)

# скорости моторов (шагов/сек)
DEFAULT_DRIVE_SPEED = 900        # скорость движения вперед и назад
DEFAULT_TURN_SPEED = 650         # скорость разворота на месте

# параметры стереокамеры и калибровки
CAM_MODE = "SIDE_BY_SIDE"        # режим захвата: SIDE_BY_SIDE (один широкий кадр) или DUAL (две камеры)
CAM_LEFT_ID = 0                  # индекс левой (или общей) камеры /dev/video0
CAM_RIGHT_ID = 2                 # индекс правой камеры для режима DUAL
CAM_WIDTH = 1280                 # ширина кадра (для SIDE_BY_SIDE делится пополам)
CAM_HEIGHT = 480                 # высота кадра
STEREO_BASELINE_MM = 60.0        # базовое расстояние между центрами объективов (мм)
STEREO_FOCAL_PX = 350.0          # фокусное расстояние в пикселях (уточняется калибратором)
CALIB_FILE = "stereo_calib.json" # файл с матрицами ректификации и параметрами калибровки
CHESSBOARD_COLS = 9              # число внутренних углов шахматной доски по горизонтали
CHESSBOARD_ROWS = 6              # число внутренних углов шахматной доски по вертикали
CHESSBOARD_SQUARE_MM = 25.0      # размер стороны клетки шахматной доски (мм)
