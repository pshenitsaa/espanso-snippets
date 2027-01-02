# espanso-snippets

Редактор сниппетов для MacOS и Linux на основе [`espanso`](https://github.com/espanso/espanso) и [`pywebview`](https://github.com/r0x0r/pywebview).

## Установка / обновление

```bash
curl -fsSL https://raw.githubusercontent.com/pshenitsaa/espanso-snippets/main/get.sh | bash && ~/.local/bin/espanso-snippets --restart
```
Обновление также доступно кнопкой **«Обновить»** в приложении.

## Необходимые зависимости
 
- `espanso` 
- `python3` (3.9+) 
- `curl`

## Хоткеи

| Действие | macOS | Linux |
| --- | --- | --- |
| Быстрое меню | `⌥⌘E` (запасной `⌥⌘Space`) | `Alt+Shift+E` |
| Выбор | `↑` / `↓` | `↑` / `↓` |
| Скопировать | `Enter` | `Enter` |
| Открыть в редакторе | `⌘Enter` | `Ctrl+Enter` |
| Закрыть | `Esc` | `Esc` |

## Функции

- Поиск, добавление, редактирование и удаление сниппетов `espanso`
- Популярные сниппеты по статистике `espanso` и копированиям из приложения
- Вкладка **«Команды»**: `bash`, `sql`, `php`, `python`, `node` — копирование в буфер, без выполнения
- Автоперезапуск `espanso` после изменений
