"""逐项处理独立评审票或验证作者诊断，共用问题标识、执行门槛和返修路由。"""
from collections import Counter
from capabilities.artifacts import HarnessError, digest


POSITIVE = ('approve', 'ready')
ROUTES = ('design', 'verification', 'revise_design_plan', 'revise_verification_plan',
          'revise_interface', 'input', 'human')


def eligible(packet):
    scores = packet['review']['scores']
    return (packet['status'] == 'COMPLETE'
            and set(scores) == {'traceability', 'evidence', 'reasoning'}
            and all(type(n) is int and 1 <= n <= 2 for n in scores.values())
            and sum(scores.values()) >= 5)


def proposals(review):
    """旧格式只能表示一个问题。通过票中的占位 feedback 不是对任何问题的表态。"""
    if 'findings' in review:
        return review['findings']
    if review['verdict'] in POSITIVE and not review['fact_conflict']:
        return []
    if review['verdict'] == 'inconclusive' and not (
            review['check_ids'] or review['feedback']['symptom'] != 'none'):
        return []
    feedback = review['feedback']
    if review['verdict'] in ('input', 'human'):
        # 旧提交常在接口合同缺失时仍带样例观察值。此类请求不向作者下发事件。
        feedback = dict(feedback, observations=[])
    return [dict(check_ids=review['check_ids'], feedback=feedback,
                 config='unspecified', location=None,
                 attribution='inconclusive' if review['verdict'] in POSITIVE else review['verdict'],
                 rationale=review['rationale'])]


def target_for(finding):
    feedback = finding['feedback']
    return {'config': finding['config'], 'location': finding['location'],
            'check_ids': sorted(set(finding['check_ids'])),
            'feedback': {'requirement_ids': sorted(set(feedback['requirement_ids'])),
                         'symptom': feedback['symptom'],
                         'observations': feedback['observations']}}


def issue_key(group, target):
    # 同一次评审绑定材料摘要。问题编号跨修复保持稳定，不以本轮责任方或票数命名。
    return 'ISSUE-' + digest({'group': group, 'target': target})[:16]


def _vote(record, position, attribution, refs, rationale):
    return dict(role=record['packet']['role_id'], position=position, attribution=attribution,
                evidence_refs=sorted(set(refs)), rationale=rationale,
                submission_hash=record.get('sha256') or digest(record['packet']),
                model=record.get('model_audit', {}).get('actual_model'))


def _prior_verification(issue, gate):
    """兼容旧提交。仅接受曾明确失败的目标修复后有逐项新实测证据。"""
    checks = issue['check_ids']
    return bool(checks and issue['repairs'] and gate['passed']
                and all(k in gate.get('measures', {}) and k in issue['last_measures']
                        and gate['measures'][k] > issue['last_measures'][k] for k in checks)
                and any(set(checks) <= set(h.get('failed_targets', [])) for h in issue['history']))


def _resolve(row, gate, prior, legacy_pass):
    votes = row['votes']
    if len({v['role'] for v in votes}) != len(votes):
        raise HarnessError('同一评审对同一问题重复表态: ' + row['issue_id'])
    row['failed_targets'] = sorted(set(row['target']['check_ids']) & set(gate.get('failures', [])))
    positions = Counter(v['position'] for v in votes)
    causes = Counter(v['attribution'] for v in votes
                     if v['position'] == 'confirm' and v['attribution'] in ROUTES)
    verdict = next((key for key, n in causes.items() if n >= 2), None)
    row.update(positions=dict(positions), counts=dict(causes), verdict=verdict, status='disputed')
    if positions['confirm'] >= 2 and verdict:
        row['status'] = 'confirmed'
    elif positions['reject'] >= 2 and not row['failed_targets']:
        row['status'] = 'rejected'
    elif not votes and prior and legacy_pass and _prior_verification(prior, gate):
        row.update(status='verified', measures={k: gate['measures'][k] for k in prior['check_ids']})


def _collect(records, group, prior, locked):
    """按精确目标合并新发现和对旧问题的答复，未提及的旧问题保留空答复。"""
    rows = {key: {'issue_id': key, 'target': i['target'], 'votes': []} for key, i in prior.items()}
    legacy_refs = {}
    for record in records:
        review = record['packet']['review']
        if 'findings' not in review:
            for finding in proposals(review):
                key = issue_key(group, target_for(finding))
                legacy_refs.setdefault(key, set()).add(tuple(sorted(set(review['evidence_refs']))))
    for record in records:
        review = record['packet']['review']
        for finding in proposals(review):
            target = target_for(finding)
            key = issue_key(group, target)
            # 旧格式无行列号，证据路径不同就先分开核实，避免同检查 ID 的两件事合票。
            if 'findings' not in review and len(legacy_refs[key]) > 1:
                target['evidence_hash'] = digest(sorted(set(review['evidence_refs'])))
                key = issue_key(group, target)
            refs = [target['location']['path']] if target['location'] else review['evidence_refs']
            rows.setdefault(key, {'issue_id': key, 'target': target, 'votes': []})['votes'].append(
                _vote(record, 'confirm', finding['attribution'], refs, finding['rationale']))
        for vote in review.get('issue_votes', []):
            key = vote['issue_id']
            if key not in prior or key in locked:
                raise HarnessError('复核票引用了非本轮问题: ' + key)
            rows[key]['votes'].append(_vote(record, vote['position'], vote['attribution'],
                                            vote['evidence_refs'], vote['rationale']))
    return rows


def ballots(records, group, gate, prior, locked, legacy_pass):
    """未提及不计反对。只沿用当前材料同一轮中无需复核的已锁定多数。"""
    rows = _collect(records, group, prior, locked)
    for key, row in rows.items():
        if key in locked:
            # 复核期间同一材料上的既定结论不能与新票合并；新的反证转人工。
            if any(v['attribution'] != locked[key]['verdict'] for v in row['votes']):
                row.update(status='disputed', verdict=None)
            else:
                rows[key] = dict(locked[key], carried=True)
            continue
        _resolve(row, gate, prior.get(key), legacy_pass)
        target = row['target']
        row['related'] = sorted(k for k, other in rows.items() if k != key and (
            set(target['check_ids']) & set(other['target']['check_ids'])
            or set(target['feedback']['requirement_ids']) & set(other['target']['feedback']['requirement_ids'])))
    for row in rows.values():
        if row['status'] == 'confirmed':
            row['minority'] = [v['role'] for v in row['votes'] if v['attribution'] != row['verdict']]
        elif row['status'] == 'rejected':
            row['minority'] = [v['role'] for v in row['votes'] if v['position'] != 'reject']
    return list(rows.values())


def diagnose(records, gate, supplement_rounds, prior, rechecking):
    """双 Agent 流程只记录验证作者的一份诊断。程序独立判断执行门槛及问题关闭。"""
    if len(records) != 1 or records[0]['packet']['task_id'] != '3.5.check':
        raise HarnessError('双 Agent 结果归因须由本轮验证作者提交一次')
    packet = records[0]['packet']
    review = packet['review']
    valid = eligible(packet)
    # 执行未过门槛时按实际缺口补跑。执行通过时，未引执行证据的 ready 不能关闭旧问题。
    if gate['passed'] and review['verdict'] == 'ready' and not any(
            path.startswith('evidence/') for path in review['evidence_refs']):
        valid = False
    ready = valid and review['verdict'] == 'ready'
    conflict = valid and review['fact_conflict']
    rows = _collect(records if valid else [], '3.5', prior, {})
    for key, row in rows.items():
        responses = row.pop('votes')
        if len(responses) > 1:
            raise HarnessError('验证作者对同一问题重复归因: ' + key)
        response = responses[0] if responses else {}
        failed = sorted(set(row['target']['check_ids']) & set(gate['failures']))
        row.update(diagnosis=response, failed_targets=failed, status='disputed', verdict=None)
        cause = response.get('attribution')
        confirmed = response.get('position') == 'confirm' and cause in ROUTES
        if confirmed and cause in ('input', 'human'):
            row.update(status='confirmed', verdict=cause)
        elif gate.get('infra_error'):
            row.update(status='awaiting_evidence')
        elif conflict:
            continue
        elif confirmed:
            row.update(status='confirmed', verdict=cause)
        elif response.get('position') == 'reject' and not failed:
            row.update(status='rejected')
        elif not response and ready and 'findings' not in review and _prior_verification(prior[key], gate):
            row.update(status='verified', measures={k: gate['measures'][k] for k in prior[key]['check_ids']})
    result = dict(verdict=None, issue_decisions=list(rows.values()))
    return _route(result, gate, supplement_rounds, rechecking, conflict, 'ready' if ready else None, dual=True)


def decide(records, group, gate, supplement_rounds, prior, locked, rechecking):
    if len(records) != 3 or len({r['packet']['role_id'] for r in records}) != 3:
        raise HarnessError('评审必须来自三个独立实例')
    models = [r.get('model_audit', {}).get('actual_model') for r in records]
    if any(r.get('model_audit', {}).get('strict') for r in records) and (not all(models) or len({m.casefold() for m in models}) != 3):
        raise HarnessError('评审实际模型缺失或重复')
    valid = [r for r in records if eligible(r['packet'])]
    rejected = [r['packet']['role_id'] for r in records if not eligible(r['packet'])]
    votes = [dict(role=r['packet']['role_id'], verdict=r['packet']['review']['verdict'],
                  scores=r['packet']['review']['scores']) for r in valid]
    counts = Counter(v['verdict'] for v in votes)
    majority = next((v for v, n in counts.items() if n >= 2), None)
    legacy_pass = majority in POSITIVE and all('findings' not in r['packet']['review'] for r in valid)
    rows = ballots(valid, group, gate, prior, locked, legacy_pass)
    result = dict(valid_votes=votes, invalid_votes=rejected, counts=dict(counts), verdict=None,
                  minority=[v['role'] for v in votes if v['verdict'] != majority], issue_decisions=rows)
    conflict = any(r['packet']['review']['fact_conflict'] for r in valid)
    for row in rows:
        if row['status'] == 'confirmed' and row['verdict'] not in ('human', 'input'):
            if gate.get('infra_error'):
                row.update(status='awaiting_evidence', verdict=None)
            elif not rechecking and (len(row['counts']) > 1 or conflict):
                row.update(status='disputed', verdict=None)
    return _route(result, gate, supplement_rounds, rechecking, conflict, majority, dual=False)


def _route(result, gate, supplement_rounds, rechecking, conflict, verdict, *, dual):
    """两种归因共用补证、人工出口、先返修方案再修实现和硬性验收规则。"""
    rows = result['issue_decisions']
    confirmed = [r for r in rows if r['status'] == 'confirmed']
    needs_human = next((r for r in confirmed if r['verdict'] in ('input', 'human')), None)
    pending = [r['issue_id'] for r in rows if r['status'] == 'disputed']
    if needs_human:
        result.update(action='human', issue_id=needs_human['issue_id'], verdict=needs_human['verdict'],
                      reason='原始输入需要人类修改' if needs_human['verdict'] == 'input' else '执行条件或权限预算需要人工处理')
    elif gate.get('infra_error'):
        result.update(action='supplement' if supplement_rounds < 1 else 'human',
                      reason='执行异常或证据不足，禁止消耗实现修复轮次')
    elif pending or conflict or (not confirmed and verdict not in POSITIVE):
        reason = ('逐项确认事实与归因: ' + ','.join(pending) if pending else
                  '评审提出需核实的事实或证据冲突' if conflict else
                  '验证作者的诊断或执行证据引用不足' if dual else '没有有效多数，或结论为证据不足')
        result.update(action='human' if rechecking else 'supplement', reason=reason, recheck=True)
    elif confirmed:
        # 方案变化会使本轮实现失效。先改方案，未派发的实现问题留在账本等待新版本复核。
        revisions = [r for r in confirmed if r['verdict'].startswith('revise_')]
        selected = revisions or confirmed
        batches = {}
        for row in selected:
            batches.setdefault(row['verdict'], []).append(row['issue_id'])
        basis = '由验证作者诊断' if dual else '分别获得有效多数'
        reason = f'{len(selected)} 项问题{basis}，按归因合并派发'
        if len(selected) < len(confirmed):
            reason += '。方案变更后重新核实实现问题'
        result.update(action='revise' if revisions else 'repair', batches=batches,
                      verdict=next(iter(batches)) if len(batches) == 1 else None, reason=reason)
        if len(selected) == 1:
            result['issue_id'] = selected[0]['issue_id']
    elif not gate['passed']:
        reason = '硬性验收条件未满足，验证作者不能豁免: ' if dual else '硬性验收条件未满足，多数票不能豁免: '
        result.update(action='supplement' if supplement_rounds < 1 else 'human',
                      reason=reason + ','.join(gate['failures']))
    else:
        reason = '验证作者确认就绪，逐项问题已关闭且硬性验收通过' if dual else '有效多数通过，逐项异议已处理且本阶段门槛满足'
        result.update(action='advance', verdict=verdict, reason=reason)
    return result
