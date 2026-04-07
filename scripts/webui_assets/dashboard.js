(function () {
    const bootstrap = window.MA_DASHBOARD_BOOTSTRAP || {};
    const state = {
        snapshot: null,
        refreshTimer: null,
    };

    const els = {};

    function byId(id) {
        return document.getElementById(id);
    }

    function text(id, value) {
        const node = typeof id === 'string' ? byId(id) : id;
        if (node) node.textContent = value;
    }

    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatAgo(isoString) {
        if (!isoString) return 'never';
        const then = new Date(isoString).getTime();
        if (Number.isNaN(then)) return isoString;
        const seconds = Math.max(0, Math.round((Date.now() - then) / 1000));
        if (seconds < 60) return `${seconds}s ago`;
        if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
        return `${Math.round(seconds / 3600)}h ago`;
    }

    function formatPosition(position) {
        if (!position) return 'Unknown';
        return `${Math.round(position.x)}, ${Math.round(position.y)}, ${Math.round(position.z)}`;
    }

    async function postJson(url, payload) {
        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(body.error || `Request failed: ${response.status}`);
        }
        return body;
    }

    async function queueTaskGraph(taskKey) {
        await postJson('/api/send_task_graph', { task_key: taskKey });
        scheduleImmediateRefresh();
    }

    async function queueAllocation(allocationKey) {
        await postJson('/api/send_skill_allocation', { allocation_key: allocationKey });
        scheduleImmediateRefresh();
    }

    async function queueSkillList(skillKey) {
        await postJson('/api/send_skill', { skill_key: skillKey });
        scheduleImmediateRefresh();
    }

    async function planRlAllocation(taskKey) {
        const response = await postJson('/api/plan_rl_allocation', {
            task_key: taskKey,
            algorithm: 'linear_q',
            episodes: 320,
            seed: 7,
        });
        scheduleImmediateRefresh();
        const metrics = response.metrics || {};
        window.setTimeout(() => {
            alert(
                `RL centralized planner finished for ${taskKey}\n` +
                `RL cost: ${metrics.rl_estimated_total_cost}\n` +
                `Baseline cost: ${metrics.baseline_estimated_total_cost}\n` +
                `Improvement: ${metrics.estimated_improvement}`
            );
        }, 50);
    }

    async function planPpoAllocation(taskKey) {
        const response = await postJson('/api/plan_rl_allocation', {
            task_key: taskKey,
            algorithm: 'ppo',
            episodes: 480,
            seed: 7,
        });
        scheduleImmediateRefresh();
        const metrics = response.metrics || {};
        window.setTimeout(() => {
            alert(
                `PPO centralized planner finished for ${taskKey}\n` +
                `PPO cost: ${metrics.rl_estimated_total_cost}\n` +
                `Baseline cost: ${metrics.baseline_estimated_total_cost}\n` +
                `Improvement: ${metrics.estimated_improvement}`
            );
        }, 50);
    }

    async function decideReview(messageId, approved) {
        await postJson('/api/review_action', {
            message_id: messageId,
            approved,
            rejection_reason: approved ? '' : 'Rejected from dashboard',
        });
        scheduleImmediateRefresh();
    }

    function renderDispatchGroup(containerId, entries, clickHandler) {
        const container = byId(containerId);
        if (!container) return;

        const keys = Object.keys(entries || {});
        if (!keys.length) {
            container.innerHTML = '<div class="empty-card">No entries available.</div>';
            return;
        }

        container.innerHTML = keys.map((key) => {
            const entry = entries[key] || {};
            return `
                <button class="dispatch-button" data-key="${escapeHtml(key)}">
                    <span class="dispatch-name">${escapeHtml(entry.name || key)}</span>
                    <span class="dispatch-desc">${escapeHtml(entry.description || '')}</span>
                </button>
            `;
        }).join('');

        Array.from(container.querySelectorAll('.dispatch-button')).forEach((button) => {
            button.addEventListener('click', async () => {
                try {
                    await clickHandler(button.dataset.key);
                } catch (error) {
                    alert(error.message);
                }
            });
        });
    }

    function renderOverview(snapshot) {
        const connection = snapshot.ue_connection || {};
        const connected = Boolean(connection.connected);
        const worldStateOk = Boolean(connection.world_state_updated_at) && !connection.world_state_error;

        const heroConnection = byId('hero-ue-connection');
        heroConnection.className = `status-pill ${connected ? 'connected' : 'disconnected'}`;
        heroConnection.textContent = connected
            ? `UE connected · ${Math.round(connection.last_poll_seconds_ago || 0)}s`
            : '等待 UE /api/* 心跳';

        const heroWorldState = byId('hero-world-state');
        heroWorldState.className = `status-pill secondary ${worldStateOk ? 'connected' : 'disconnected'}`;
        heroWorldState.textContent = worldStateOk
            ? `world_state OK · ${formatAgo(connection.world_state_updated_at)}`
            : (connection.world_state_error ? `world_state error` : '等待 world_state');

        text('overview-ue-poll', connected ? 'Connected' : 'Disconnected');
        text(
            'overview-ue-poll-detail',
            connected
                ? `最近一次轮询约 ${Math.round(connection.last_poll_seconds_ago || 0)} 秒前。`
                : '还没有收到来自 UE 的平台轮询或 HITL 轮询。'
        );

        text('overview-world-state', worldStateOk ? 'Streaming' : 'Unavailable');
        text(
            'overview-world-state-detail',
            worldStateOk
                ? `最近 world_state 快照更新于 ${formatAgo(connection.world_state_updated_at)}。`
                : (connection.world_state_error || 'UE local HTTP /api/world_state 还不可用。')
        );

        text('overview-pending-reviews', String(snapshot.summary?.pending_review_count || 0));
        text(
            'overview-pending-reviews-detail',
            snapshot.summary?.pending_review_count
                ? '网页审批即可继续推进 task_graph -> allocation -> skill_list。'
                : '当前没有待审批项。'
        );

        text('overview-observed-robots', String(snapshot.summary?.observed_robot_count || 0));
        text(
            'overview-observed-robots-detail',
            `配置 ${snapshot.summary?.configured_robot_count || 0} 台，当前观测 ${snapshot.summary?.observed_robot_count || 0} 台。`
        );
    }

    function renderReviews(snapshot) {
        const container = byId('review-list');
        const reviews = (snapshot.reviews || []).slice(0, 8);
        if (!reviews.length) {
            container.innerHTML = '<div class="empty-card">当前没有待审批计划。</div>';
            return;
        }

        container.innerHTML = reviews.map((review) => {
            const statusClass = escapeHtml(review.status || 'pending');
            const decisionLine = review.status === 'pending'
                ? `<div class="review-actions">
                        <button class="review-action approve" data-id="${escapeHtml(review.message_id)}" data-approved="true">Approve</button>
                        <button class="review-action reject" data-id="${escapeHtml(review.message_id)}" data-approved="false">Reject</button>
                   </div>`
                : '';
            return `
                <article class="review-card">
                    <div class="review-card-header">
                        <div>
                            <h3>${escapeHtml(review.catalog_key)}</h3>
                            <div class="review-meta">${escapeHtml(review.review_type)} · submitted ${escapeHtml(formatAgo(review.submitted_at))}</div>
                        </div>
                        <span class="status-tag ${statusClass}">${escapeHtml(review.status)}</span>
                    </div>
                    ${review.rejection_reason ? `<p class="review-meta">Reason: ${escapeHtml(review.rejection_reason)}</p>` : ''}
                    ${decisionLine}
                </article>
            `;
        }).join('');

        Array.from(container.querySelectorAll('.review-action')).forEach((button) => {
            button.addEventListener('click', async () => {
                try {
                    await decideReview(button.dataset.id, button.dataset.approved === 'true');
                } catch (error) {
                    alert(error.message);
                }
            });
        });
    }

    function renderRobots(snapshot) {
        const container = byId('fleet-grid');
        const robots = snapshot.robots || [];
        if (!robots.length) {
            container.innerHTML = '<div class="empty-card">等待机器人状态...</div>';
            return;
        }

        container.innerHTML = robots.map((robot) => {
            const planHtml = (robot.plan || []).slice(0, 5).map((item) => `
                <div class="plan-pill ${escapeHtml(item.status || 'pending')}">
                    T${escapeHtml(item.time_step)} · ${escapeHtml(item.skill || 'unknown')} · ${escapeHtml(item.status || 'pending')}
                </div>
            `).join('');

            return `
                <article class="robot-card">
                    <div class="robot-card-header">
                        <div>
                            <h3>${escapeHtml(robot.label)}</h3>
                            <div class="robot-meta">${escapeHtml(robot.type)} · ${escapeHtml(robot.location_label || 'no area label')}</div>
                        </div>
                        <span class="status-tag ${escapeHtml(robot.runtime_status || 'unknown')}">${escapeHtml(robot.runtime_status || 'unknown')}</span>
                    </div>
                    <div class="robot-meta-grid">
                        <div class="robot-stat">
                            <span class="robot-stat-label">Battery</span>
                            <span class="robot-stat-value">${robot.battery_level == null ? 'N/A' : `${escapeHtml(robot.battery_level)}%`}</span>
                        </div>
                        <div class="robot-stat">
                            <span class="robot-stat-label">Current Skill</span>
                            <span class="robot-stat-value">${escapeHtml(robot.current_skill || 'Idle')}</span>
                        </div>
                        <div class="robot-stat">
                            <span class="robot-stat-label">Time Step</span>
                            <span class="robot-stat-value">${robot.current_time_step == null ? 'N/A' : `T${escapeHtml(robot.current_time_step)}`}</span>
                        </div>
                        <div class="robot-stat">
                            <span class="robot-stat-label">Position</span>
                            <span class="robot-stat-value">${escapeHtml(formatPosition(robot.position))}</span>
                        </div>
                    </div>
                    <div class="robot-plan">
                        ${planHtml || '<div class="empty-card">当前没有分配到计划。</div>'}
                    </div>
                </article>
            `;
        }).join('');
    }

    function buildTaskGraphMermaid(snapshot) {
        const taskGraph = snapshot.task_graph?.data;
        if (!taskGraph) return '';

        const graphRoot = taskGraph.task_graph || taskGraph;
        const nodes = Array.isArray(graphRoot.nodes) ? graphRoot.nodes : [];
        const edges = Array.isArray(graphRoot.edges) ? graphRoot.edges : [];
        if (!nodes.length) return '';

        const lines = ['graph LR'];
        const sanitize = (value) => String(value || 'node').replace(/[^a-zA-Z0-9_]/g, '_');
        nodes.forEach((node) => {
            const taskId = node.task_id || node.id || node.node_id || 'node';
            const label = node.description || taskId;
            lines.push(`${sanitize(taskId)}["${String(label).replace(/"/g, "'")}"]`);
        });
        edges.forEach((edge) => {
            const fromId = edge.from_node_id || edge.from || edge.source;
            const toId = edge.to_node_id || edge.to || edge.target;
            if (fromId && toId) {
                lines.push(`${sanitize(fromId)} --> ${sanitize(toId)}`);
            }
        });
        return lines.join('\n');
    }

    async function renderTaskGraph(snapshot) {
        const statusNode = byId('task-graph-status');
        const metaNode = byId('task-graph-meta');
        const container = byId('task-graph-diagram');
        const taskGraph = snapshot.task_graph;

        if (!taskGraph) {
            statusNode.className = 'mini-badge';
            statusNode.textContent = 'No Task Graph';
            metaNode.textContent = '尚未下发任务图。';
            container.innerHTML = '<div class="empty-card">没有可视化任务图。</div>';
            return;
        }

        statusNode.className = `mini-badge ${escapeHtml(taskGraph.status || 'pending')}`;
        statusNode.textContent = taskGraph.status || 'pending';
        metaNode.textContent = `${taskGraph.task_key} · updated ${formatAgo(taskGraph.updated_at)}`;

        const definition = buildTaskGraphMermaid(snapshot);
        if (!definition) {
            container.innerHTML = '<div class="empty-card">当前任务图没有可渲染节点。</div>';
            return;
        }

        const mermaidId = `task-graph-${Date.now()}`;
        container.innerHTML = `<div class="mermaid" id="${mermaidId}">${escapeHtml(definition)}</div>`;
        try {
            await mermaid.run({ nodes: [container] });
        } catch (error) {
            container.innerHTML = `<div class="empty-card">Mermaid render failed: ${escapeHtml(error.message)}</div>`;
        }
    }

    function renderTimeline(snapshot) {
        const badge = byId('plan-status-badge');
        const meta = byId('plan-meta');
        const container = byId('timeline-wrap');
        const source = snapshot.skill_allocation || snapshot.skill_list;
        const sourceKind = snapshot.skill_allocation ? 'Skill Allocation' : 'Skill List';

        if (!source) {
            badge.className = 'mini-badge';
            badge.textContent = 'No Plan';
            meta.textContent = '尚未生成技能分配或 skill list。';
            container.innerHTML = '<div class="empty-card">没有可视化执行计划。</div>';
            return;
        }

        badge.className = `mini-badge ${escapeHtml(source.status || 'pending')}`;
        badge.textContent = source.status || 'pending';
        meta.textContent = `${sourceKind} · updated ${formatAgo(source.updated_at)}`;

        const robots = snapshot.robots || [];
        if (!robots.length) {
            container.innerHTML = '<div class="empty-card">等待机器人数据以渲染时间轴。</div>';
            return;
        }

        const rows = robots.map((robot) => {
            const plan = (robot.plan || []).map((item) => `
                <tr>
                    <td>T${escapeHtml(item.time_step)}</td>
                    <td>
                        <span class="timeline-cell-skill">${escapeHtml(item.skill || 'unknown')}</span>
                        <span class="timeline-cell-status">${escapeHtml(item.status || 'pending')}</span>
                    </td>
                </tr>
            `).join('');
            return `
                <div class="timeline-row">
                    <div class="timeline-row-header">
                        <strong>${escapeHtml(robot.label)}</strong>
                        <span class="status-tag ${escapeHtml(robot.runtime_status || 'unknown')}">${escapeHtml(robot.runtime_status || 'unknown')}</span>
                    </div>
                    ${plan
                        ? `<table class="timeline-table">
                            <thead><tr><th>Step</th><th>Skill</th></tr></thead>
                            <tbody>${plan}</tbody>
                           </table>`
                        : '<div class="empty-card">No assigned plan.</div>'}
                </div>
            `;
        }).join('');

        container.innerHTML = rows;
    }

    function renderFeedback(snapshot) {
        const badge = byId('feedback-badge');
        const container = byId('feedback-wrap');
        const feedback = snapshot.latest_time_step_feedback;
        const completion = snapshot.latest_skill_list_completed;

        if (!feedback && !completion) {
            badge.className = 'mini-badge';
            badge.textContent = 'Idle';
            container.innerHTML = '<div class="empty-card">等待执行反馈。</div>';
            return;
        }

        if (feedback) {
            badge.className = 'mini-badge connected';
            badge.textContent = `T${feedback.time_step}`;
            const items = (feedback.feedbacks || []).map((entry) => {
                const meta = entry.data || {};
                const robotLabel = meta.robot_label || entry.agent_id || 'Unknown';
                return `
                    <article class="feedback-item">
                        <div class="feedback-header">
                            <strong>${escapeHtml(robotLabel)}</strong>
                            <span class="status-tag ${entry.success ? 'completed' : 'failed'}">${entry.success ? 'completed' : 'failed'}</span>
                        </div>
                        <div class="feedback-line">${escapeHtml(entry.skill || 'unknown')} · ${escapeHtml(entry.message || '')}</div>
                    </article>
                `;
            }).join('');
            container.innerHTML = items || '<div class="empty-card">该时间步没有反馈条目。</div>';
            return;
        }

        badge.className = `mini-badge ${completion.completed ? 'connected' : 'disconnected'}`;
        badge.textContent = completion.completed ? 'Completed' : 'Stopped';
        container.innerHTML = `
            <article class="feedback-item">
                <div class="feedback-header">
                    <strong>Skill List Summary</strong>
                    <span class="status-tag ${completion.completed ? 'completed' : 'failed'}">${completion.completed ? 'completed' : 'stopped'}</span>
                </div>
                <div class="feedback-line">${escapeHtml(completion.message || '')}</div>
                <div class="feedback-line">Progress: ${escapeHtml(completion.completed_time_steps || 0)} / ${escapeHtml(completion.total_time_steps || 0)}</div>
            </article>
        `;
    }

    async function fetchSnapshot() {
        const response = await fetch('/api/dashboard_state');
        if (!response.ok) {
            throw new Error(`dashboard_state failed: ${response.status}`);
        }
        state.snapshot = await response.json();
        renderAll();
    }

    async function renderAll() {
        if (!state.snapshot) return;
        renderOverview(state.snapshot);
        renderReviews(state.snapshot);
        renderRobots(state.snapshot);
        renderTimeline(state.snapshot);
        renderFeedback(state.snapshot);
        await renderTaskGraph(state.snapshot);
    }

    function scheduleImmediateRefresh() {
        window.clearTimeout(state.refreshTimer);
        state.refreshTimer = window.setTimeout(() => {
            fetchSnapshot().catch((error) => console.error(error));
        }, 250);
    }

    function init() {
        mermaid.initialize({ startOnLoad: false, securityLevel: 'loose' });

        renderDispatchGroup('dispatch-task-graphs', bootstrap.taskGraphs, queueTaskGraph);
        renderDispatchGroup('dispatch-allocations', bootstrap.skillAllocations, queueAllocation);
        renderDispatchGroup('dispatch-skill-lists', bootstrap.skillLists, queueSkillList);
        renderDispatchGroup('dispatch-rl-task-graphs', bootstrap.taskGraphs, planRlAllocation);
        renderDispatchGroup('dispatch-ppo-task-graphs', bootstrap.taskGraphs, planPpoAllocation);

        fetchSnapshot().catch((error) => {
            console.error(error);
            alert(error.message);
        });
        window.setInterval(() => {
            fetchSnapshot().catch((error) => console.error(error));
        }, 1500);
    }

    document.addEventListener('DOMContentLoaded', init);
})();
