# Окружения ClipMaker (Poly Haven, CC0)

Здесь лежат CC0-ассеты [Poly Haven](https://polyhaven.com), которые
`environments.py` использует для процедурных 3D-локаций (`room`, `office`, `lab`,
`warehouse`, `workshop`, `park`, `street`, `beach`, `forest`, `spaceport`).
Всего ~22 МБ; при отсутствии файлов локации всё равно строятся — материалы и
модели заменяются процедурными заглушками (в лог пишется `ENV_WARN`).

```
polyhaven/
  hdri/       studio_small_08_1k.hdr (1K HDRI, свет и отражения интерьеров)
  textures/   наборы Diffuse + Rough + nor_gl (1K) для полов и стен:
              asphalt_02, beige_wall_001, herringbone_parquet, painted_plaster_wall
  models/     9 glTF-моделей 1K (CoffeeTable_01, Shelf_01, sofa_02,
              modern_arm_chair_01, modern_ceiling_lamp_01, hanging_picture_frame_01,
              potted_plant_01, potted_plant_02, antique_ceramic_vase_01)
```

## Лицензия

Все ассеты Poly Haven распространяются по лицензии **CC0** (общественное
достояние): https://polyhaven.com/license — их можно свободно использовать,
изменять и распространять, в том числе в коммерческих проектах, без указания
авторства. Оригиналы: https://polyhaven.com/a/<имя_ассета>.
