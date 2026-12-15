# ARCHITECTURE.md — архитектура DetProf v3.3 (справка для людей)

Файл НЕ читается агентом в работе (это правило из AGENT.md). Здесь —
устройство движка, контракты рубежей и протоколы подпроцессов.

## 1. Ответственность модулей (detprof/)

| Модуль | Роль |
|---|---|
| config.py | единый источник чисел, путей и имён (константы) |
| cli.py | пульт: 6 команд, адаптеры аргументов, коды выхода |
| __main__.py | точка входа `python -m detprof` |
| seals.py | пломбы: sha256-хэши, область include/exclude, EVE-позывной |
| wavelock.py | билет-замок волны: allow, snapshot, backup, validate_allow, «Откат» |
| brief.py | печать билета (<= 25 строк) + открытие замка |
| g1_integrity.py | рубеж G1: лимиты кода, импорты, кодировка, карта, билет, пломбы |
| g2_contracts.py | рубеж G2: данные против обещаний формата, счётчики, _stand |
| g5_seams.py | рубеж G5: стыки модулей, сквозной эталон |
| probe.py | щуп G3b: проверочные копии кода в подпроцессах |
| bench.py | хронометр G4: 5 изолированных запусков, медиана |
| heatmap.py | карта нагрева HEATMAP.md (пишут команды) |
| build.py | сборка dist/, дымовой прогон, BUILDINFO |
| fixtures.py | эталоны golden/poison, судья, самопроверка стенда _stand |
| rules.py, schema.py | правила равенства и схемы значений |
| maplib.py | разбор MAP.md и сверка дрейфа (loc, импорты, nb/E-рёбра) |
| wavelock/brief | см. выше; restore = команда wavelock.cmd |

## 2. Контракты рубежей

- Каждый рубеж (g1, g2, g5, bench) отдаёт run_gate(root) -> dict:
  {"status", "color", "summary", "red": [...], "yellow": [...]}.
  Особый статус "stand" означает «стенд сломан»: cli выдаёт код 30.
- Команды (brief/bench/build/restore) отдают cmd(root, ns) -> dict:
  {"color", "status", "summary", "next", "warnings", "gates"}.
  Статусы BLOCKED / BLOCKED: NO_RELEASE_TARGET / BROKEN_BUILD / OK;
  исключение RuntimeError — красный (20) с трассировкой.
- Цвета: GREEN/YELLOW/RED; итог run — худший цвет рубежей.

## 3. Пломбы (seals.py)

1. Алгоритм sha256-lf: файл читается байтами, CRLF -> LF, sha256-hex;
   записи сортируются по пути; digest = sha256(конкатенации "path=digest\n").
2. Область: include манифеста ∪ config.DEFAULT_INCLUDE (detprof/,
   CONSTITUTION.md, AGENT.md, .clinerules); исключения — exclude манифеста
   ∪ config.DEFAULT_EXCLUDE (detprof/reports, STATUS.md, HEATMAP.md, dist,
   build, .venv, pycache, .pyc, .o, .git) плюс EXTRA_EXCLUDE замка
   (SEALS.json, .git). Исключения действуют всегда, даже при устаревшем
   манифесте.
3. Нарушения: MODIFIED (хэш не совпал), DELETED (файл исчез),
   UNTRACKED (новый файл в области).
4. SEAL-ID = EVE-позывной: short = digest[:8].upper(); система =
   systems[int(digest[8:16], 16) % len(systems)]; корабль =
   ships[int(digest[16:24], 16) % len(ships)]; итог
   «short - Система - Корабль». Словарь — detprof/eve_lexicon.json
   (системы и корабли); при его отсутствии — просто short-hex.
5. Запись — save_manifest: временный файл + os.replace (атомарно);
   вызывается ТОЛЬКО seal --approve.

## 4. Билет-замок (wavelock.py)

- validate_allow(paths): нормализация (backslash -> "/", отброс "./");
  отказы: пустой путь, абсолютный путь, любой сегмент "." или "..",
  завершающий "/" или каталог, служебный файл (is_excluded по
  DEFAULT_EXCLUDE + EXTRA_EXCLUDE), больше WAVE_MAX_FILES=2 явных файлов;
  итог allow = явные + MAP.md.
- open_ticket(root, wave, allow): wave.json (allow, snapshot=tracked(),
  backed) + backup-копии существующих allow-файлов.
- check_boundary(root): сверка текущего дерева со snapshot; всё вне allow
  и изменившееся — нарушение I-13.
- do_restore(root): allow-файлы к backup байт-в-байт, новые по allow —
  удаляются; идемпотентно; пишет ОТКАТ в STATUS.md.

## 5. Щуп G3b (probe.py) — протокол подпроцесса

- Родитель генерирует мутации исходника (сравнения < <=, == !=; + <-> -;
  снятие not; 0 <-> 1 — кроме индексов x[0]/x[1] и границ range), не более
  PROBE_MAX=5 на узел, в стабильном порядке обхода дерева.
- Каждая копия исполняется ОТДЕЛЬНЫМ процессом:
  [sys.executable, "-m", "detprof.probe", "--mutant", spec.json], cwd=корень,
  env = os.environ + PYTHONHASHSEED=0, PYTHONDONTWRITEBYTECODE=1,
  PYTHONPATH=<корень репозитория>.
- spec.json: {"src": <путь к mutant.py>, "golden": путь|None, "poison": путь|None}.
- Дочерний процесс: исполняет копию, зовёт fixtures.judge(golden, poison,
  run), печатает ОДНУ строку JSON {"killed": bool, "why", "violations": n},
  код выхода 0. Зависание срубается тайм-охраной PROBE_TIMEOUT_S=2.0 и
  считается «убитым»; сбой подпроцесса — RuntimeError (красный).
- Покрытие = убито/всего; ниже PROBE_COVERAGE_MIN=80% сборка блокируется.

## 6. Хронометр G4 (bench.py) — протокол 5 запусков

- measure(node, inputs): BENCH_RUNS=5 подпроцессов
  [sys.executable, "-m", "detprof.bench", "--run-node", node, *inputs],
  env как у щупа, тайм-охрана BENCH_TIMEOUT_S.
- Дочерний процесс: загружает узел, читает входы байтами, меряет
  perf_counter на run() по всем входам, печатает {"ms": float}.
- Метрика: stats = {med (медиана), max, n}. Вердикт speed_verdict:
  RED только при med > RED_FACTOR*bud или > RED_FACTOR*base (2x);
  медленнее ориентира в пределах 2x — жёлтое; иначе зелёное.
- История пишется в detprof/reports/heat_history.tsv (7 полей через таб),
  карта нагрева рисуется heatmap.render с сортировкой «худший сверху».

## 7. Рубеж G2 — пороги данных

- golden/<узел>: пар NN.in/NN.out + manifest.json (правило eq);
  минимум GOLDEN_MIN=5 пар.
- poison/<узел>: пробы NN.in + manifest.json (ожидаемый отказ type +
  msg_prefix); минимум POISON_MIN=2 проб.
- golden без пары в poison — нарушение; каталоги с "_" (_e2e, _stand) —
  служебные, счётчики их не касаются.
- _stand: заведомо невалидные кейсы; если валидатор их ПРИНЯЛ — стенд
  сломан (код 30, I-12).
- Поведение отказов проверяет судья fixtures.judge: эталон — совпадение с
  .out по правилу eq; проба — ровно тот отказ, что в манифесте;
  молчаливый запасной путь — нарушение.

## 8. Коды выхода

| Код | Цвет | Значение |
|---|---|---|
| 0 | ЗЕЛЁНЫЙ | нарушений нет |
| 10 | ЖЁЛТЫЙ | замечания, пропуски; работа продолжается |
| 20 | КРАСНЫЙ | нарушение (код, данные, лимиты, исключение в src/) |
| 30 | стенд сломан | ТОЛЬКО самопроверка _stand или повреждённые файлы движка |

## 9. История миграции v3.3

- Фаза 1 (P1): единый config.py; пломбы с 8-символьным SEAL-ID; пульт на
  6 команд с изоляцией рубежей; чистка удалённых модулей (профиль,
  телеметрия, двойники).
- Фаза 2 (P2): щуп в песочнице с тайм-охраной и исключениями для 0/1;
  строгие счётчики G2 и статус "stand"; хронометр в изолированных
  процессах; карта нагрева без температурных порогов; сборка без G3.
- Фаза 3 (P3): EVE-позывные SEAL-ID (ХЭШ - Система - Корабль); замок с
  validate_allow и билет на 1–2 явных файла; AGENT.md + .clinerules
  (пакетный режим вместо автопилота); разделение документации
  (CONSTITUTION.md / README.md / docs/); финальная верификация.
