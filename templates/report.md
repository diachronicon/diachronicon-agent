# {{ construction.surface }}
{% if construction.formula_hint %}
**Формула**: {{ construction.formula_hint }}
{% endif -%}
{%- if construction.notes %}
**Заметки**: {{ construction.notes }}
{% endif %}

## Список изменений
{% for stage in final_stages %}
### {{ stage.order_index }}. {{ cap1(stage.short_name) }}

- **Отношение**: {{ low1(stage.relation) }}
- **Описание**: {{ low1(stage.description) }}
- **Формула**: {{ stage.formula }}
- **Уровень**: {{ stage.level }}
- **Тип**: {{ stage.change_type }}
- **Подтип**: {{ stage.subtype or "—" }}
- **Первое вхождение**: {{ first_long(stage) }}
- **Последнее вхождение**: {{ last_long(stage) }}
- **Комментарий к примерам**: {{ low1(stage.attestation_comment) }}
{%- if stage.notes %}
- **Заметки после пересмотра**: {{ low1(stage.notes) }}
{%- endif %}
{% if not loop.last %}---{% endif %}
{% endfor %}
{% if special_cases %}
## Особые случаи
{% for sc in special_cases %}
### {{ loop.index }}. {{ cap1(kind_label(sc.kind)) }}

{{ low1(sc.description) }}
{% if sc.indicative_example_ids %}
Примеры из корпуса:
{% for eid in sc.indicative_example_ids -%}
- {{ example_long(eid) }}
{% endfor -%}
{% endif %}
{% endfor %}
{% endif -%}
{% if homonymy_criteria and homonymy_criteria.strip() %}
## Омонимия

{{ homonymy_criteria }}
{% endif %}
## Сводная таблица изменений

| № | Изменение | Формула | Первое вхождение | Последнее вхождение | Отношение |
|---|---|---|---|---|---|
{% for stage in final_stages -%}
| {{ stage.order_index }} | {{ cell(cap1(stage.short_name)) }} | {{ cell(stage.formula) }} | {{ first_short(stage) }} | {{ last_short(stage) }} | {{ cell(low1(stage.relation)) }} |
{% endfor %}
{%- if reasoning_summary %}
## Общие примечания после пересмотра

{{ reasoning_summary }}
{% endif %}
