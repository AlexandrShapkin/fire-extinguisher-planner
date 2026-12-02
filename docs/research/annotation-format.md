# Формат ручной разметки

Разметка хранится как JSON `annotation-v1`:

```json
{"schema_version":"annotation-v1","region_id":"...","source_sha256":"64 hex",
 "page_or_layout":"page:1","bbox":[x0,y0,x1,y1],"reviewed":false,"reviewer":null,
 "walls":[[[x,y],[x,y]]],"doors":[[[x,y],[x,y]]],
 "rooms":[[[x,y],[x,y],[x,y],[x,y],[x,y]]]}
```

Для эксперимента скопируйте предложенный overlay в
`data/private/derived/annotations/<id>.json`, исправьте стены, двери и комнаты,
затем установите `reviewed:true` и укажите `reviewer`. Эти файлы и исходные
планы никогда не коммитятся. Замкнутые loops и конечные координаты обязательны.
Точность остаётся `NOT_RUN`, пока человек явно не подтвердил разметку.
`score_annotations` сопоставляет линии по Hausdorff distance, а комнаты по IoU.
