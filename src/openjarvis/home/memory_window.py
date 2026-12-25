"""A small window that shows what Jarvis remembers and can erase it."""

from __future__ import annotations

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.home.memory import FILE_NAME, Memory

_TEXT = {
    "en": {
        "title": "What Jarvis remembers",
        "empty": "Jarvis remembers nothing.",
        "not_kept": "(status of the building, not kept)",
        "erase": "Erase everything",
        "forget": "Forget this person",
        "sure": "Erase everything Jarvis remembers? This cannot be undone.",
        "sure_person": "Forget {name}? This cannot be undone.",
        "close": "Close",
    },
    "fr": {
        "title": "Ce que Jarvis retient",
        "empty": "Jarvis ne retient rien.",
        "not_kept": "(état du bâtiment, non conservé)",
        "erase": "Tout effacer",
        "forget": "Oublier cette personne",
        "sure": "Effacer tout ce que Jarvis retient ? C'est définitif.",
        "sure_person": "Oublier {name} ? C'est définitif.",
        "close": "Fermer",
    },
}


def main() -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    settings = load_config().tools.home_assistant
    words = _TEXT.get(settings.language, _TEXT["en"])
    memory = Memory(get_config_dir() / FILE_NAME, settings.memory_days)

    root = tk.Tk()
    root.title(words["title"])
    root.geometry("640x520")
    bar = ttk.Frame(root, padding=10)
    bar.pack(side="bottom", fill="x")
    frame = ttk.Frame(root, padding=(10, 10, 10, 0))
    frame.pack(fill="both", expand=True)
    scroll = ttk.Scrollbar(frame)
    scroll.pack(side="right", fill="y")
    text = tk.Text(frame, wrap="word", font=("Segoe UI", 11), yscrollcommand=scroll.set)
    text.pack(fill="both", expand=True)
    scroll.config(command=text.yview)
    person = ttk.Combobox(bar, state="readonly", width=20)

    def show() -> None:
        text.config(state="normal")
        text.delete("1.0", "end")
        text.insert("1.0", memory.as_text(words))
        text.config(state="disabled")
        people = memory.people()
        person["values"] = people
        person.set(people[0] if people else "")

    def forget() -> None:
        name = person.get()
        question = words["sure_person"].format(name=name)
        if name and messagebox.askyesno(words["title"], question, default="no"):
            memory.forget(name)
            show()

    def erase() -> None:
        if messagebox.askyesno(words["title"], words["sure"], default="no"):
            memory.forget()
            show()

    person.pack(side="left")
    ttk.Button(bar, text=words["forget"], command=forget).pack(side="left", padx=6)
    ttk.Button(bar, text=words["close"], command=root.destroy).pack(side="right")
    ttk.Button(bar, text=words["erase"], command=erase).pack(side="right", padx=6)
    show()
    root.mainloop()


if __name__ == "__main__":
    main()
