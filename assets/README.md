# 3D-модели для scene3d.py

В репозитории лежат только те модели, которые нужны `scene3d.py`:

- `hero.glb` — уникальная героиня **hero**: VRoid-аватар + 13 анимаций Mixamo
  и мимика (shape keys `Fcl_ALL_*`). Собрана локально скриптом
  `mixamo/build_hero.py` из `Hero.blend` и FBX Mixamo (папка `mixamo/` в git не
  входит — она нужна только для пересборки).
- `chars/` — персонажи KayKit Character Pack (Adventures): `Rogue`, `Mage`,
  `Barbarian`, `Knight`, `Rogue_Hooded` — только glTF-версия
  (`Characters/gltf`).
- `city/` — KayKit City Builder Bits (улица, парк, склад): только `Assets/gltf`.
- `furniture/` — KayKit Furniture Bits (комната, офис): только `Assets/gltf`.
- `extra/` — **необязательная локальная** папка (в git не входит): можно
  положить Mixamo-героев `Soldier.glb` и `Xbot.glb`; `scene3d.py` подхватит их
  автоматически и будет использовать для мужских ролей вместо KayKit. Mixamo
  FAQ разрешает royalty-free использование моделей и анимаций в проектах, но не
  даёт явного права распространять сами GLB-файлы, поэтому в репозиторий они
  не добавлены.

FBX/OBJ/Unity-дубли и картинки-превью KayKit (около 115 МБ) в git не входят и
`scene3d.py` не нужны. Оригинальные паки KayKit — Kay Lousberg,
https://kaylousberg.itch.io (лицензия CC0, см. `chars/.../LICENSE.txt`).

Если какого-то файла нет, `scene3d.py` не падает: рисует процедурного героя
(`make_figure`) или предмет-заглушку (`fallback_props`), а без `hero.glb`
женские роли играют Rogue/Mage.
