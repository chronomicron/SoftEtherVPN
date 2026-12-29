# GUI translations

The GUI uses Qt Linguist catalogs. English text is the source text in the
Python UI and `translations/softether_gui_fr_FR.ts` and
`translations/softether_gui_ja_JP.ts` are the editable French and Japanese
catalogs. Qt's `.ts` format records source context and location and can be
edited with Qt Linguist. Keep placeholders such as `{count}` and `%1` intact.

After adding or changing marked UI text, run
`./translations/build_translations.sh`. This refreshes catalog entries with
`pyside6-lupdate` and compiles `.qm` runtime catalogs with `pyside6-lrelease`.
The GUI loads the system language by default when a matching catalog exists.
The Language menu can choose English, French, Japanese, or the system language.
Changing that choice takes effect after restarting the GUI.

Translators should edit only the `<translation>` elements in the `.ts` files,
leave source strings and context names intact, and run the build script before
submitting changes. A new language needs a matching `softether_gui_<locale>.ts`
catalog, an entry in `i18n.py`, and the `-ts` and compile lists in the build
script.

The first catalog migration covers visible widget labels, menu text, dialog
text, and GUI-generated activity messages. Server names, operator-provided
labels, IP addresses, protocol output, and raw diagnostic details remain in
their original form.
