"""Generate a fully synthetic long transcript for G06/L01."""
import argparse
from pathlib import Path

def generate():
    lines = ["Speaker 1: START. Запуск только после проверки лимитов."]
    for i in range(1, 1101):
        if i == 551:
            lines.append("Speaker 2: MIDDLE. Дополнительно сверим реестр возвратов до пятницы.")
        lines.append(f"Speaker {1 + i % 2}: Синтетическая операция {i}: сверка очереди платежей, статус требует проверки.")
    lines.extend(["Speaker 1: END. Исключение: спорные возвраты только после ответа партнёра.", "Speaker 2: Согласовано, запуск после проверки лимитов."])
    return "\n".join(lines) + "\n"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("long-transcript.txt"))
    args = parser.parse_args()
    args.output.write_text(generate(), encoding="utf-8")
    print(args.output)
