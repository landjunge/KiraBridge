# KiraBridge 0.8.0 RC93

This private candidate has separate Intel Mac and Linux server packages.

## Changes since RC92

- **Card standard 2:** `kb-appcard/2` cards are read, shown and run; `/1` stays readable.
- **System tools:** `cli` routes run through the runner of KiraBridge App Atlas, which is not
  part of the package. A receipt counts only for exactly that runner code.
- **Carried evidence** is shown as carried over, not as freshly tested.
- **Automatic take-over:** `kirabridge appcards source FOLDER` picks up new card versions.
- **Paths:** file arguments, including paths typed into text fields, stay inside the
  caller's allowed roots; a symlink as the last part is refused.
- **Mac acceptance script:** the version check compares the reported version number.

Apple cards in `/2` are not published yet. See [App cards](APP-CARDS.md).
