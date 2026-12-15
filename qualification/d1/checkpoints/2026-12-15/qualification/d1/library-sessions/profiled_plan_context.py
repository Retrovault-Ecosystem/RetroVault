"""Translate the held D1 gate's context using the installed Library ticket."""
from . import library_admission as admission
from .library_pins import TEMPLATE_SHA256


def read_template(raw):
    return admission.CartridgeTemplate.decode(raw, TEMPLATE_SHA256)


def build_plan(template_raw, **identities):
    return read_template(template_raw).bind(**identities)


def encode_context(plan, template_raw, **deadline):
    return admission.encode_context(read_template(template_raw), plan, **deadline)


def verify_context(raw, template_raw, **checks):
    return admission.verify_context(read_template(template_raw), raw, **checks)
