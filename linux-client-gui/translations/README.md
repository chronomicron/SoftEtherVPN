# GUI translations

The GUI uses Qt Linguist catalogs. English text is the source text in the
Python UI and `translations/softether_gui_fr_FR.ts` and
`translations/softether_gui_ja_JP.ts` are the editable French and Japanese
catalogs. Qt's `.ts` format records source context and location and can be
edited with Qt Linguist or any text editor. French is an active, partially
translated catalog. Unfinished or empty French entries fall back to the
English source text at runtime, so contributors can translate incrementally.
Keep placeholders such as `{count}` and `%1` intact.

After adding or changing marked UI text, run
`./translations/build_translations.sh`. This refreshes catalog entries with
`pyside6-lupdate` and compiles `.qm` runtime catalogs with `pyside6-lrelease`.
Keep format placeholders inside the translated source template, then apply
`.format(...)` to the translated result. Translate display labels separately
when they are inserted into a message. Internal state values and action keys
must remain stable English identifiers for comparisons and control flow.
The test suite checks translation call order and exercises a Japanese runtime
catalog lookup for a GUI-generated status message.
The GUI loads the system language by default when a matching catalog exists.
The Language menu can choose English, French, Japanese, or the system language.
After changing the choice, the GUI offers **Restart now** and **Cancel**.
Restart now closes and relaunches the GUI with the saved selection. Cancel
keeps the selection for the next restart. Restarting the GUI does not stop the
SoftEther Client or Sentry services.

Translators can open `softether_gui_fr_FR.ts` and fill or revise its
`<translation>` elements. Leave source strings and context names intact, then
run the build script before submitting changes. A new language needs a matching `softether_gui_<locale>.ts`
catalog, an entry in `i18n.py`, and the `-ts` and compile lists in the build
script.

The catalogs cover visible widget labels, menu and dialog text, hover
tooltips, and GUI-generated activity messages. Server names, operator-provided
labels, IP addresses, protocol output, and raw diagnostic details remain in
their original form.
