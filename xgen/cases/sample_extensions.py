"""Пробы устойчивости расширений на заимствованных объектах образца."""

from .. import generate, identity, paths, textio, values, versioning, xmlwrite
from ..errors import GenerateError
from ..render import det_uuid, template_set
from . import extensions


def _child(kind, owner, folder, model, rules, state):
    """Тот же шаблон для отдельного файла и встроенного дочернего объекта."""
    name = kind + "_Base"
    full = owner + "." + name
    collection = rules["collections"].get(kind)
    dst = folder / collection / name if collection else folder
    children = [_child(k, full, dst, model, rules, state)
                for k in rules["children"].get(kind, [])]
    roles = (generate.descriptor_roles(kind) if kind in generate.descriptors()
             else rules["roles"].get(kind, []))
    data = dict(
        kind=kind, name=name, xmlVersion=versioning.current(),
        uuid=det_uuid("Extension." + kind, full), objectBelonging="Adopted",
        extendedConfigurationObject=det_uuid(kind, full),
        hasInternalInfoContent=bool(roles),
        generatedTypes=identity.generated_types(full, roles, full),
        hasResilience=versioning.at_least(versioning.current(), extensions.load_profile()["resilienceSince"]),
        hasChildObjects=bool(children),
        childObjects="\n".join(children),
        emptyChildObjects=not children and bool(model.child_object_order(kind)),
        hasChangeError=any(p.name == "ActionOnConfigurationExtensionChangeError"
                           for p in model.properties(kind)),
        **state)
    data.update(rules.get("options", {}).get(kind, {}))
    text = template_set(paths.TEMPLATES).render("AdoptedObject_template.xml", {"adopted": data})
    if collection:
        textio.write_xml(dst.with_suffix(".xml"), text)
        return xmlwrite.element(kind, values.text(name))
    start, end = xmlwrite.block(text, kind)
    return text[start:end]


def build(root, model, rules, start):
    """По одному расширению на состояние из реестра устойчивости."""
    xml = versioning.current()
    kinds = extensions.matrix_kinds(xml) + rules["extra_kinds"]
    objects = [(kind, kind + "_Base") for kind in kinds]
    profile = extensions.load_profile()
    states = extensions.resilience_variants()
    if not versioning.at_least(xml, profile["resilienceSince"]):
        states = states[:1]
    for index, state in enumerate(states, start=start):
        src = root / f"{index:02}" / "src"
        extensions.build_extension(
            src, xml_version=xml, model=model, resilience=state, base_objects=objects,
            adopted_children=profile["matrixAdoptedChildren"], include_own=False,
            include_own_children=False)
        path = src / "Configuration.xml"
        text = path.read_text(encoding="utf-8-sig")
        uid = det_uuid("Configuration", "Матрица")
        text = text.replace("<ConfigurationExtensionPurpose>",
                            f"<ExtendedConfigurationObject>{uid}</ExtendedConfigurationObject>"
                            "<ConfigurationExtensionPurpose>")
        textio.write_xml(path, text)
        for kind, name in objects:
            children = rules["children"].get(kind)
            if not children:
                continue
            owner = src / generate.collection_of(kind) / name
            path = owner.with_suffix(".xml")
            text = path.read_text(encoding="utf-8-sig")
            if text.count("<ChildObjects/>") != 1:
                raise GenerateError(f"Нет пустого списка детей у {kind}")
            items = [_child(k, name, owner, model, rules, state) for k in children]
            block = xmlwrite.element("ChildObjects", {"inner": "".join(items)}, "\t\t")
            textio.write_xml(path, text.replace("<ChildObjects/>", block))
