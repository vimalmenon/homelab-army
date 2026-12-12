#!/usr/bin/env python3

import sys
import yaml
from pathlib import Path


DEFAULT_PATH = "services/grafana-stack/alerting-rules.yaml"
VALID_SEVERITIES = {"critical", "warning", "info"}
VALID_STATES = {"OK", "Alerting", "NoData", "Error"}


def _load_docs(path: Path) -> tuple[list[object], list[str]]:
    try:
        with path.open(encoding="utf-8") as file:
            docs = [doc for doc in yaml.safe_load_all(file) if doc is not None]
    except (OSError, yaml.YAMLError) as exc:
        return [], [f"could not read YAML file {path}: {exc}"]
    return docs, []


def validate(path: Path) -> list[str]:
    errors: list[str] = []
    docs, load_errors = _load_docs(path)

    if load_errors:
        return load_errors
    if not docs:
        return ["file contains no readable YAML documents"]

    groups_doc = next(
        (doc for doc in docs if isinstance(doc, dict) and "groups" in doc),
        None,
    )
    if groups_doc is None:
        errors.append("no alerting rules (groups) document found")

    contact_point_names: set[str] = set()
    contact_points_present = False

    for doc in docs:
        if not isinstance(doc, dict) or "contactPoints" not in doc:
            continue

        contact_points_present = True
        contact_points = doc["contactPoints"]

        if not isinstance(contact_points, list):
            errors.append("contactPoints document has a non-list contactPoints value")
            continue

        for index, contact_point in enumerate(contact_points):
            if not isinstance(contact_point, dict):
                errors.append(f"contact point {index + 1} is not a mapping")
                continue

            name = contact_point.get("name")
            if isinstance(name, str):
                contact_point_names.add(name)
            else:
                errors.append(f"contact point {index + 1} is missing a string name")

    for doc in docs:
        if not isinstance(doc, dict) or "policies" not in doc:
            continue

        policies = doc["policies"]
        if not isinstance(policies, list):
            errors.append("policies document has a non-list policies value")
            continue

        for index, policy in enumerate(policies):
            if not isinstance(policy, dict):
                errors.append(f"policy {index + 1} is not a mapping")
                continue

            receiver = policy.get("receiver")
            if contact_points_present and receiver not in contact_point_names:
                errors.append(
                    f"policy {index + 1} receiver {receiver!r} "
                    "does not match a known contact point"
                )

    if groups_doc is None:
        return errors

    groups = groups_doc["groups"]
    if not isinstance(groups, list):
        return errors + ["groups document has a non-list groups value"]

    seen_uids: dict[object, tuple[str, str]] = {}

    for group_index, group in enumerate(groups):
        if not isinstance(group, dict):
            errors.append(f"group {group_index + 1} is not a mapping")
            continue

        folder = group.get("folder")
        name = group.get("name")
        group_label = (
            repr(name) if isinstance(name, str) else f"group {group_index + 1}"
        )

        if not isinstance(folder, str):
            errors.append(f"group {group_label} requires a string folder")
        if not isinstance(name, str):
            errors.append(f"group {group_label} requires a string name")

        rules = group.get("rules")
        if not isinstance(rules, list):
            errors.append(f"group {group_label} requires a list of rules")
            continue

        for rule_index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                errors.append(
                    f"group {group_label} rule {rule_index + 1} is not a mapping"
                )
                continue

            uid = rule.get("uid")
            title = rule.get("title")
            rule_label = f"group {group_label} rule uid={uid!r} title={title!r}"

            required_keys = (
                "uid",
                "title",
                "condition",
                "data",
                "noDataState",
                "execErrState",
                "labels",
            )

            for key in required_keys:
                if key not in rule:
                    errors.append(f"{rule_label} is missing required key {key!r}")

            if "uid" in rule:
                try:
                    if uid in seen_uids:
                        previous_group, previous_title = seen_uids[uid]
                        errors.append(
                            f"{rule_label} duplicates uid {uid!r} "
                            f"(already used by group {previous_group!r} "
                            f"title={previous_title!r})"
                        )
                    else:
                        seen_uids[uid] = (group_label, str(title))
                except TypeError:
                    errors.append(f"{rule_label} has an unhashable uid")

            data = rule.get("data")
            if not isinstance(data, list) or not data:
                errors.append(f"{rule_label} data must be a non-empty list")
                data = []

            ref_ids: set[object] = set()

            for data_index, item in enumerate(data):
                item_label = f"{rule_label} data item {data_index + 1}"

                if not isinstance(item, dict):
                    errors.append(f"{item_label} is not a mapping")
                    continue

                if "refId" not in item:
                    errors.append(f"{item_label} is missing required key 'refId'")
                else:
                    try:
                        ref_ids.add(item["refId"])
                    except TypeError:
                        errors.append(f"{item_label} has an unhashable refId")

                model = item.get("model")
                if not isinstance(model, dict):
                    errors.append(f"{item_label} requires a model mapping")
                elif "expr" in model and (
                    not isinstance(model["expr"], str)
                    or not model["expr"].strip()
                ):
                    errors.append(
                        f"{item_label} model expr must be a non-empty string"
                    )

            if "condition" in rule:
                try:
                    condition_matches = rule["condition"] in ref_ids
                except TypeError:
                    condition_matches = False

                if not condition_matches:
                    errors.append(
                        f"{rule_label} condition {rule['condition']!r} "
                        "does not match any data refId"
                    )

            labels = rule.get("labels")
            if not isinstance(labels, dict):
                errors.append(f"{rule_label} labels must be a mapping")
            elif labels.get("severity") not in VALID_SEVERITIES:
                errors.append(
                    f"{rule_label} severity must be one of "
                    f"{sorted(VALID_SEVERITIES)!r}"
                )

            annotations = rule.get("annotations")
            if not isinstance(annotations, dict) or not annotations.get("summary"):
                errors.append(f"{rule_label} annotations must contain a summary")

            for state_key in ("noDataState", "execErrState"):
                if state_key in rule and rule[state_key] not in VALID_STATES:
                    errors.append(
                        f"{rule_label} {state_key} must be one of "
                        f"{sorted(VALID_STATES)!r}"
                    )

            if "for" in rule and (
                not isinstance(rule["for"], str) or not rule["for"].strip()
            ):
                errors.append(f"{rule_label} 'for' must be a non-empty string")

    return errors


def main() -> int:
    path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).resolve().parent.parent / DEFAULT_PATH
    )

    print(f"Validating Grafana alert rules: {path}")
    errors = validate(path)

    if errors:
        for error in errors:
            print(f"  ✗ {error}")
        print(f"FAILED: {len(errors)} errors")
        return 1

    docs, _ = _load_docs(path)
    groups_doc = next(
        doc for doc in docs if isinstance(doc, dict) and "groups" in doc
    )
    groups = groups_doc["groups"]
    n_groups = len(groups)
    n_rules = sum(len(group.get("rules", [])) for group in groups)

    print(f"✓ {n_rules} alert rules valid across {n_groups} groups")
    return 0


if __name__ == "__main__":
    sys.exit(main())
