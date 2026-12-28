"""Short, role-specific guidance shared by Block agents and follow-up jobs."""
from capabilities import artifacts as a
from plugins import catalog

ROLES = {
    'contract': ('input_check', 'module_planner', 'collab_criteria', 'plan_judge'),
    'design': ('design_plan', 'design_impl', 'collab_design'),
    'verification': ('verification_plan', 'verification_impl', 'collab_verification', 'collab_mutants'),
    'debug': ('collab_debug',),
    'closure': ('collab_audit', 'collab_exit_review', 'collab_plan_review', 'plan_auditor',
                'plan_reviewer', 'result_reviewer'),
}


def cards(framework=catalog.ROOT):
    return a.read_config(a.safe_file(framework, 'capabilities/methods.yaml'))


def guidance(framework, method, pins):
    card = cards(framework)[method]
    lines = [f"## {card['title']}", card['do'], card['evidence'], card['exit'],
             '仅用本任务授权的输入，在现有输出合同内体现以上要点。']
    for name, digest in pins.items():
        bundle = catalog.load(name, framework, expected=digest)
        if method in bundle.manifest['methods']:
            lines.append(bundle.knowledge)
    return '\n\n'.join(lines) + '\n'


def instructions(framework, state, task):
    role = task['role_type']
    method = next((key for key, roles in ROLES.items() if role in roles), None)
    if not method:
        return ''
    if task.get('mode') == 'repair':
        method = 'debug'
    return '\n' + guidance(framework, method, state['baseline']['configs'].get('plugin_pins', {}))
