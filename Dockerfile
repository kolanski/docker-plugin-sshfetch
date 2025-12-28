FROM python:3.12-alpine

# Устанавливаем git, openssh, curl, unzip для всех типов fetch
RUN apk add --no-cache git openssh-client curl unzip

# Копируем плагин
COPY plugin.py /plugin.py

# Создаём директорию для томов (должна совпадать с propagatedMount)
RUN mkdir -p /mnt/volumes

ENTRYPOINT ["python3", "/plugin.py"]
