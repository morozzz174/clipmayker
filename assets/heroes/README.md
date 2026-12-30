# Реестр героев

Сюда кладутся собственные или CC0-модели героев в формате `.glb`/`.gltf`, которые
должны попасть в git и приезжать после `git clone`.

- Имя героя = имя файла без расширения (`Mei.glb` → `Mei`).
- Mixamo-модели (как `Soldier.glb` и `Xbot.glb`) кладутся в
  `assets/extra/` — на стадии разработки эта папка тоже в git, а реестр находит
  её так же, как `assets/heroes/`.
- Пол, масштаб, поворот и ручной маппинг клипов задаются в `heroes.json` в этой
  папке; `assets/extra/heroes.json` (если есть) дополняет и переопределяет его.

```json
{
  "Mei": {
    "gender": "female",
    "scale": 0.95,
    "yaw_deg": 0,
    "actions": {
      "Armature|Idle": "Idle",
      "Armature|Walk": "Walking_A"
    }
  }
}
```

Поля записи:

- `gender`: `female`, `male` или `any` (по умолчанию `any` — модель может
  играть любую роль).
- `scale`: масштаб модели (по умолчанию `1.0`).
- `yaw_deg`: доворот вокруг вертикали в градусах (по умолчанию `0`).
- `actions`: необязательный ручной маппинг «сырое имя клипа → действие».
  Вместо канонического имени можно указать действие сценария (`stand`, `walk`,
  `run`, `talk`, `wave`, `sit`, `jump`, `fall`, `punch`, `pickup`, `throw`,
  `scared`, `lie`).
- `sit`: `true`/`false`, принудительно разрешить/запретить сидячие сцены.
  По умолчанию `true`, если у модели есть клип `Sit_Chair_Idle`.

Канонические действия: `Idle`, `Walking_A`, `Running_A`, `Interact`, `Cheer`,
`Sit_Chair_Idle`, `Jump_Full_Short`, `Death_A`,
`Unarmed_Melee_Attack_Punch_A`, `PickUp`, `Throw`, `Dodge_Backward`, `Lie_Idle`.

Имена клипов читаются из GLB/GLTF автоматически. Реестр сам распознаёт варианты
вроде `Idle_Character`, `Walk`, `Run`, `agree`, `headShake`, `pick_up`, отбрасывает
`TPose` и клипы пальцев (`Idle_mixamorig:LeftHandPinky3`) и выбирает по одному
клипу на действие. `heroes.json` нужен только для явных исключений.
