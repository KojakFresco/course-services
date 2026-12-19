Файлы для ЛР8 Course Service

Расположение:
- docker-compose.yml — корень репозитория.
- .env.example — корень репозитория; скопировать в .env.
- .github/workflows/ci.yml — GitHub Actions.
- course-service/Dockerfile — multi-stage Dockerfile.
- course-service/.dockerignore — исключения build context.

Запуск из корня репозитория:
1. Скопировать .env.example в .env.
2. Заменить POSTGRES_PASSWORD и JWT_SECRET.
3. docker compose build
4. docker compose up -d
5. docker compose ps
6. Проверить API: http://127.0.0.1:8000/service
7. Swagger: http://127.0.0.1:8000/docs

Логи:
- docker compose logs -f api
- docker compose logs -f worker
- docker compose logs -f scheduler

Остановка:
- docker compose down
- docker compose down -v  # удалит данные PostgreSQL и Redis

Важные детали:
- Worker:
  taskiq worker course_service.infrastructure.task_queue.broker:broker
  course_service.infrastructure.task_queue.tasks --ack-type when_executed --workers 1
- Scheduler:
  taskiq scheduler course_service.infrastructure.task_queue.broker:scheduler
  course_service.infrastructure.task_queue.tasks
- Scheduler импортирует tasks, чтобы зарегистрировать dispatch_outbox.
- Миграции выполняются отдельным одноразовым сервисом migrate до старта API и Worker.
- На хост опубликован только API (127.0.0.1:8000). PostgreSQL, Redis, Worker и Scheduler доступны только внутри сети Compose.
- Materials Storage не включён: это внешний необязательный сервис, адрес и способ запуска которого не заданы.
- В текущем pyproject.toml runtime-зависимости находятся в группе dev. Поэтому образ устанавливает все группы из uv.lock. Для отдельного production dependency set их следует вынести в [project.dependencies] и обновить uv.lock.
- CI запускает имеющиеся тесты, линтер, mypy и сборку образа. Testcontainers пока не добавлен: для полного выполнения этого пункта ЛР8 нужно добавить тест с реальным PostgreSQL и настроить Docker в CI.
