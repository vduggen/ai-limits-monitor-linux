import assert from "node:assert/strict";
import test from "node:test";

import {
  buildMenuView,
  buildPanelLabels,
  buildSnapshotView,
  buildWindowView,
  formatReset,
  windowObservationState,
} from "../test-support/snapshot-model.js";

const NOW = Date.parse("2026-09-30T12:00:00.000Z");

function snapshotText(accounts, createdAt = new Date(NOW).toISOString(), version = 1) {
  return JSON.stringify({ version, createdAt, accounts });
}

function account({
  id,
  label = id,
  provider = "claude",
  status = "ok",
  displayMode = "remaining",
  windows = [],
  plan,
  email,
}) {
  return { id, label, provider, status, displayMode, windows, plan, email };
}

function window({
  id,
  kind,
  label,
  usedPercent,
  remainingPercent = 100 - usedPercent,
  resetsAt,
  resetSource,
  resetCheckedAt,
}) {
  return { id, kind, label, usedPercent, remainingPercent, resetsAt, resetSource, resetCheckedAt };
}

test("missingAndInvalidSnapshotsReturnExplicitStates", () => {
  assert.deepEqual(buildSnapshotView(null, NOW), {
    state: "missing",
    createdAt: null,
    ageMs: null,
    timestampInFuture: false,
    accounts: [],
    indicators: { claude: [], codex: [] },
  });
  assert.equal(buildSnapshotView("{", NOW).state, "invalid");
  assert.equal(buildSnapshotView(snapshotText([], new Date(NOW).toISOString(), 2), NOW).state, "invalid");
  assert.equal(buildSnapshotView(JSON.stringify({ version: 1, createdAt: "not-a-date", accounts: [] }), NOW).state, "invalid");
  assert.equal(buildSnapshotView(JSON.stringify({ version: 1, createdAt: new Date(NOW).toISOString() }), NOW).state, "invalid");
});

test("staleAndInvalidTimestampsAreClassifiedSafely", () => {
  const currentAccount = account({
    id: "claude",
    windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 })],
  });
  const stale = buildSnapshotView(
    snapshotText([currentAccount], new Date(NOW - 120_001).toISOString()),
    NOW,
  );

  assert.equal(stale.state, "stale");
  assert.equal(stale.ageMs, 120_001);
  assert.deepEqual(stale.indicators.claude, [
    { kind: "session", label: "Sessão", value: 60, mode: "remaining" },
  ]);

  const future = buildSnapshotView(
    snapshotText([currentAccount], new Date(NOW + 5_000).toISOString()),
    NOW,
  );
  assert.equal(future.state, "ready");
  assert.equal(future.ageMs, 0);
  assert.equal(future.timestampInFuture, true);
  assert.match(buildMenuView(future, NOW).statusText, /no futuro/);
  assert.match(buildPanelLabels(future).claude, /horário incerto/);
});

test("malformedAccountsAndStatusesAreHandledSafely", () => {
  const view = buildSnapshotView(
    snapshotText([
      null,
      account({ id: "unsupported-provider", provider: "other" }),
      account({ id: "unknown-status", status: "pending" }),
      account({ id: "empty-windows", provider: "codex", displayMode: "unexpected", windows: null, plan: 42, email: 7 }),
      account({
        id: "errored",
        provider: "codex",
        status: "error",
        windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 90 })],
      }),
      account({
        id: "unsupported",
        status: "unsupported",
        windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 90 })],
      }),
      account({
        id: "healthy",
        displayMode: "unexpected",
        plan: 42,
        email: "user@example.test",
        windows: [
          null,
          window({ id: "bad-kind", kind: "daily", label: "Diária", usedPercent: 1 }),
          window({ id: "session", kind: "session", label: "Sessão", usedPercent: 25 }),
        ],
      }),
    ]),
    NOW,
  );

  assert.deepEqual(view.accounts.map(({ id }) => id), ["empty-windows", "errored", "unsupported", "healthy"]);
  assert.equal(view.accounts[0].displayMode, "remaining");
  assert.deepEqual(view.accounts[0].windows, []);
  assert.equal(view.accounts[0].plan, undefined);
  assert.equal(view.accounts[0].email, undefined);
  assert.equal(view.accounts[3].displayMode, "remaining");
  assert.deepEqual(view.accounts[3].windows.map(({ id }) => id), ["session"]);
  assert.equal(view.indicators.codex.length, 0);
  assert.deepEqual(view.indicators.claude, [
    { kind: "session", label: "Sessão", value: 75, mode: "remaining" },
  ]);
});

test("plan names use title casing while preserving product and multiplier casing", () => {
  const view = buildSnapshotView(snapshotText([
    account({ id: "claude-pro", plan: "claude_pro" }),
    account({ id: "codex-plus", provider: "codex", plan: "plus" }),
    account({ id: "claude-max", plan: "MAX_20X" }),
    account({ id: "chatgpt-business", plan: "chatgpt business" }),
  ]), NOW);

  assert.deepEqual(view.accounts.map((item) => item.plan), [
    "Claude Pro",
    "Plus",
    "Max 20x",
    "ChatGPT Business",
  ]);
});

test("mixedDisplayModesChooseMostConstrainedIndicators", () => {
  const view = buildSnapshotView(
    snapshotText([
      account({
        id: "used-account",
        displayMode: "used",
        windows: [
          window({ id: "session", kind: "session", label: "Sessão", usedPercent: 60 }),
          window({ id: "weekly", kind: "weekly", label: "Semanal", usedPercent: 40 }),
          window({ id: "monthly", kind: "monthly", label: "Mensal", usedPercent: 10 }),
        ],
      }),
      account({
        id: "remaining-account",
        displayMode: "remaining",
        windows: [
          window({ id: "session", kind: "session", label: "Sessão", usedPercent: 70 }),
          window({ id: "weekly", kind: "weekly", label: "Semanal", usedPercent: 25 }),
          window({ id: "monthly", kind: "monthly", label: "Mensal", usedPercent: 30 }),
        ],
      }),
    ]),
    NOW,
  );

  assert.deepEqual(view.indicators.claude, [
    { kind: "session", label: "Sessão", value: 30, mode: "remaining" },
    { kind: "weekly", label: "Semanal", value: 40, mode: "used" },
  ]);
});

test("invalidResetTimesUseFallbackText", () => {
  assert.equal(formatReset(undefined, NOW), "reset não informado");
  assert.equal(formatReset("not-a-date", NOW), "reset não informado");
  assert.equal(formatReset(new Date(NOW).toISOString(), NOW).endsWith("(em 0m)"), true);
});

test("menuViewExplainsCacheStatesAndFiltersUnsupportedAccounts", () => {
  const missing = buildMenuView(buildSnapshotView(null, NOW), NOW);
  assert.equal(missing.statusText, "Cache ainda não disponível.");
  assert.equal(missing.emptyText, "Nenhum dado no cache.");

  const invalid = buildMenuView(buildSnapshotView("{", NOW), NOW);
  assert.equal(invalid.statusText, "Cache inválido.");

  const current = buildMenuView(buildSnapshotView(snapshotText([]), NOW), NOW);
  assert.equal(current.statusText, "Cache atualizado há 0s.");

  const view = buildSnapshotView(
    snapshotText([
      {
        ...account({ id: "claude-error", status: "error", plan: "Pro", email: "claude@example.test" }),
        error: "Falha de autenticação",
      },
      account({
        id: "codex-ok",
        provider: "codex",
        displayMode: "used",
        windows: [window({ id: "weekly", kind: "weekly", label: "Semanal", usedPercent: 32, resetsAt: "2026-10-01T12:00:00.000Z" })],
      }),
      account({ id: "unsupported", provider: "claude", status: "unsupported" }),
    ], new Date(NOW - 240_000).toISOString()),
    NOW,
  );
  const menu = buildMenuView(view, NOW);

  assert.match(menu.statusText, /Cache desatualizado/);
  assert.match(menu.statusText, /há 4min/);
  assert.deepEqual(menu.groups.map(({ provider }) => provider), ["claude", "codex"]);
  const claudeMenuAccount = menu.groups[0].accounts[0];
  assert.equal(claudeMenuAccount.id, "claude-error");
  assert.equal(claudeMenuAccount.provider, "claude");
  assert.equal(claudeMenuAccount.title, "claude-error · Pro");
  assert.equal(claudeMenuAccount.metadata, "claude@example.test");
  assert.equal(claudeMenuAccount.error, "Falha de autenticação");
  assert.deepEqual(claudeMenuAccount.windows, []);
  const codexMenuAccount = menu.groups[1].accounts[0];
  assert.equal(codexMenuAccount.id, "codex-ok");
  assert.equal(codexMenuAccount.provider, "codex");
  assert.equal(codexMenuAccount.title, "codex-ok");
  assert.equal(codexMenuAccount.metadata, "Fonte: Codex");
  assert.equal(codexMenuAccount.error, null);
  assert.equal(codexMenuAccount.windows[0].text,
    `Semanal: 32% usado · ${formatReset("2026-10-01T12:00:00.000Z", NOW)}`);
  assert.equal(codexMenuAccount.windows[0].percent, 32);
  assert.equal(codexMenuAccount.windows[0].mode, "used");

  const unsupportedOnly = buildMenuView(buildSnapshotView(
    snapshotText([account({ id: "unsupported", status: "unsupported" })]),
    NOW,
  ), NOW);
  assert.equal(unsupportedOnly.groups.length, 0);
  assert.equal(unsupportedOnly.emptyText, "Nenhuma conta reportou limites utilizáveis.");
});

test("desktop percentages can show the age and source of a carried exact reset", () => {
  const view = buildSnapshotView(snapshotText([{
    ...account({
      id: "claude-desktop",
      windows: [window({
        id: "session",
        kind: "session",
        label: "Sessão",
        usedPercent: 42,
        resetsAt: "2026-09-30T16:00:00.000Z",
        resetSource: "oauth",
        resetCheckedAt: new Date(NOW - 5 * 60_000).toISOString(),
      })],
    }),
    checkedAt: new Date(NOW - 60_000).toISOString(),
    source: "desktop",
  }]), NOW);

  const windowView = buildMenuView(view, NOW).groups[0].accounts[0].windows[0];
  assert.match(windowView.text, /Sessão: 58% restante/);
  assert.match(windowView.text, /reset OAuth lido há 5min/);
});

test("menuViewExplainsAccountsWithoutReportedLimits", () => {
  const view = buildSnapshotView(
    snapshotText([account({ id: "empty-account", windows: [] })]),
    NOW,
  );
  const menu = buildMenuView(view, NOW);

  assert.equal(menu.groups[0].accounts[0].noLimits, "Esta conta não reportou limites.");
});

test("current account readings show their source and capture age", () => {
  const view = buildSnapshotView(snapshotText([{
    ...account({
      id: "claude-local",
      label: "Claude local",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 })],
    }),
    checkedAt: new Date(NOW - 10 * 60_000).toISOString(),
    source: "statusLine",
    stale: false,
  }]), NOW);

  const menu = buildMenuView(view, NOW);
  assert.equal(menu.groups[0].accounts[0].metadata,
    "Fonte: status line local · leitura há 10min");
});

test("reused account readings keep their values, age, source, and refresh error visible", () => {
  const view = buildSnapshotView(snapshotText([{
    ...account({
      id: "claude-local",
      label: "Claude local",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 })],
    }),
    checkedAt: new Date(NOW - 10 * 60_000).toISOString(),
    source: "statusLine",
    stale: true,
    error: "OAuth em espera por HTTP 429.",
  }]), NOW);

  const menu = buildMenuView(view, NOW);
  assert.match(menu.statusText, /sem dados atuais/);
  assert.equal(menu.groups[0].accounts[0].metadata,
    "Fonte: status line local · leitura há 10min (antiga)");
  assert.match(menu.groups[0].accounts[0].error, /HTTP 429/);
  assert.match(menu.groups[0].accounts[0].windows[0].text, /60% restante/);
  assert.match(menu.groups[0].accounts[0].windows[0].text, /antiga/);
  assert.equal(buildPanelLabels(view).claude, "Claude 60% (antigo)");
  assert.equal(buildPanelLabels(view).entries[0].text, "CL 60% (antigo)");
});

test("panelLabelsMarkStaleValuesAsOld", () => {
  const stale = buildSnapshotView(snapshotText([
    account({
      id: "claude",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 })],
    }),
  ], new Date(NOW - 120_001).toISOString()), NOW);

  const { groups, ...labels } = buildPanelLabels(stale);
  assert.deepEqual(groups, [{ provider: "claude", entries: labels.entries }]);
  assert.deepEqual(labels, {
    claude: "Claude 60% (antigo)",
    codex: "Codex --% (antigo)",
    entries: [
      { provider: "claude", initials: "C", text: "C 60% (antigo)" },
    ],
  });
});

test("panelEntriesShowUsableAccountsWithInitialsAndTheirConfiguredValues", () => {
  const view = buildSnapshotView(snapshotText([
    account({
      id: "claude-personal",
      label: "Claude pessoal",
      provider: "claude",
      windows: [
        window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 }),
        window({ id: "weekly", kind: "weekly", label: "Semanal", usedPercent: 65 }),
        window({ id: "monthly", kind: "monthly", label: "Mensal", usedPercent: 5 }),
      ],
    }),
    account({
      id: "claude-work",
      label: "Claude trabalho max",
      provider: "claude",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 20 })],
    }),
    account({
      id: "codex-personal",
      label: "Codex pessoal",
      provider: "codex",
      displayMode: "used",
      windows: [
        window({ id: "session", kind: "session", label: "Sessão", usedPercent: 96 }),
        window({ id: "weekly", kind: "weekly", label: "Semanal", usedPercent: 55 }),
      ],
    }),
    account({
      id: "claude-error",
      label: "Claude erro",
      status: "error",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 99 })],
    }),
    account({ id: "codex-empty", provider: "codex", windows: [] }),
    account({
      id: "codex-unsupported",
      provider: "codex",
      status: "unsupported",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 99 })],
    }),
  ]), NOW);

  assert.deepEqual(buildPanelLabels(view).entries, [
    { provider: "claude", initials: "CP", text: "CP 60\u2009·\u200935%" },
    { provider: "claude", initials: "CTM", text: "CTM 80%" },
    { provider: "claude", initials: "CE", text: "CE --% (erro)", tooltip: "Claude erro · Não foi possível consultar esta conta." },
    { provider: "codex", initials: "CP", text: "CP 96\u2009·\u200955%" },
  ]);
});

test("panelModesCompareUsageBeforeFormattingAndPreservePerAccountErrors", () => {
  const session = (usedPercent) => window({ id: "s", kind: "session", label: "Sessão", usedPercent });
  const weekly = (usedPercent) => window({ id: "w", kind: "weekly", label: "Semanal", usedPercent });
  const view = buildSnapshotView(snapshotText([
    account({ id: "a", windows: [weekly(98), session(20)] }),
    account({ id: "b", displayMode: "used", windows: [weekly(30), session(80)] }),
    { ...account({ id: "c", status: "error", windows: [session(100)] }), error: "Falha C" },
  ]), NOW);
  const texts = (mode) => buildPanelLabels(view, mode).entries.map(entry => entry.text);
  assert.deepEqual(texts(), ["A 80\u2009·\u20092%", "B 80\u2009·\u200930%", "C --% (erro)"]);
  assert.deepEqual(texts("full"), texts());
  assert.deepEqual(texts("invalid"), texts());
  assert.deepEqual(texts("max"), ["A 2%", "B 80%", "C --% (erro)"]);
  assert.deepEqual(texts("summary"), ["2% restante ×3 !"]);
  assert.match(buildPanelLabels(view, "summary").entries[0].tooltip, /c .*Falha C/);
  view.accounts[1].windows = [session(100)];
  assert.deepEqual(texts("summary"), ["100% usado ×3 !"]);
});

test("compactModesConsiderEveryReportedWindowAndIgnoreEmptyProviders", () => {
  const view = buildSnapshotView(snapshotText([
    account({ id: "a", displayMode: "used", windows: [
      window({ id: "s", kind: "session", label: "Sessão", usedPercent: 60 }),
      window({ id: "w", kind: "weekly", label: "Semanal", usedPercent: 50 }),
      window({ id: "m", kind: "monthly", label: "Mensal", usedPercent: 95 }),
    ] }),
    account({ id: "empty", provider: "codex" }),
  ]), NOW);
  for (const [mode, expected] of [["full", "A 60\u2009·\u200950%"], ["max", "A 95%"], ["summary", "95% ×1"]]) {
    const { groups } = buildPanelLabels(view, mode);
    assert.deepEqual(groups.map(group => group.provider), ["claude"]);
    assert.deepEqual(groups[0].entries.map(entry => entry.text), [expected]);
  }
});

test("panelModesKeepRetainedValuesAndWarningsEvenInTheSummary", () => {
  const observedAt = new Date(NOW - 180_000).toISOString();
  const view = buildSnapshotView(snapshotText([
    { ...account({ id: "a", status: "error", windows: [
      { ...window({ id: "s", kind: "session", label: "Sessão", usedPercent: 90 }), observedAt },
    ] }), stale: true, error: "Falha A" },
    { ...account({ id: "b", status: "error" }), error: "Falha B" },
  ]), NOW);
  for (const mode of ["full", "max"]) {
    const [first, second] = buildPanelLabels(view, mode).entries;
    assert.equal(first.text, "A 10% ~ ! (antigo)");
    assert.match(first.tooltip, /Falha A/);
    assert.equal(second.text, "B --% (erro)");
  }
  const summary = buildPanelLabels(view, "summary").entries[0];
  assert.equal(summary.text, "10% ×2 ~ ! (antigo)");
  assert.match(summary.tooltip, /Falha A\n.*Falha B/);
  view.accounts.shift();
  view.timestampInFuture = true;
  assert.equal(buildPanelLabels(view, "summary").entries[0].text, "--% (erro) ×1 (horário incerto)");
});

test("panelEntriesOmitUnconfiguredProvidersAndMarkStaleValues", () => {
  const stale = buildSnapshotView(snapshotText([
    account({
      id: "codex-personal",
      label: "Codex pessoal",
      provider: "codex",
      windows: [window({ id: "session", kind: "session", label: "Sessão", usedPercent: 80 })],
    }),
  ], new Date(NOW - 120_001).toISOString()), NOW);

  assert.deepEqual(buildPanelLabels(stale).entries, [
    { provider: "codex", initials: "CP", text: "CP 20% (antigo)" },
  ]);
  assert.deepEqual(buildPanelLabels(buildSnapshotView(null, NOW)).entries, []);
});

test("sharedSnapshotBuildsLocalFirstCardViewAndKeepsLegacyMenuText", () => {
  const observedAt = new Date(NOW - 30_000).toISOString();
  const sourceEventAt = new Date(NOW - 45_000).toISOString();
  const localWindow = window({
    id: "session",
    kind: "session",
    label: "Sessão",
    usedPercent: 37,
    resetsAt: new Date(NOW + 60 * 60_000).toISOString(),
  });
  Object.assign(localWindow, {
    source: "claude-statusline",
    observedAt,
    sourceEventAt,
    identityConfidence: "profile",
    bindingGeneration: "generation-a",
    windowDurationMins: 300,
  });
  const text = snapshotText([{
    ...account({ id: "claude-local", label: "Claude local", windows: [localWindow] }),
    collection: {
      identityConfidence: "profile",
      nextRetryAt: new Date(NOW + 5 * 60_000).toISOString(),
      revision: 4,
    },
  }]);
  const view = buildSnapshotView(text, NOW);
  const menu = buildMenuView(view, NOW);
  const menuAccount = menu.groups[0].accounts[0];
  const menuWindow = menuAccount.windows[0];
  const cardWindow = buildWindowView(view.accounts[0].windows[0], "remaining", NOW);
  const { accessibleText, ...cardView } = cardWindow;

  assert.equal(menuWindow.text.startsWith("Sessão: 63% restante · "), true);
  assert.equal(menuWindow.id, "session");
  assert.equal(menuWindow.sourceText, "CLI Claude · statusline local");
  assert.equal(menuWindow.observedAt, sourceEventAt);
  assert.equal(menuAccount.id, "claude-local");
  assert.match(menuAccount.metadata, /identidade não confirmada/i);
  assert.equal(menuAccount.nextRetryAt, new Date(NOW + 5 * 60_000).toISOString());
  assert.deepEqual(cardView, {
    id: "session",
    kind: "session",
    label: "Sessão (5h)",
    percent: 63,
    mode: "remaining",
    fillRatio: 0.63,
    severity: "normal",
    state: "observed",
    sourceText: "CLI Claude · statusline local",
    ageText: "Observado há 45s",
    resetText: formatReset(localWindow.resetsAt, NOW),
    resetsAt: localWindow.resetsAt,
    observedAt: sourceEventAt,
  });
  assert.match(accessibleText, /Observação local recebida/);
});

test("windowObservationStateUses120SecondFreshnessAndExpiresAtReset", () => {
  assert.equal(windowObservationState({ observedAt: new Date(NOW - 119_999).toISOString() }, NOW), "observed");
  assert.equal(windowObservationState({ observedAt: new Date(NOW - 120_000).toISOString() }, NOW), "last-known");
  assert.equal(windowObservationState({ observedAt: new Date(NOW + 5_001).toISOString() }, NOW), "last-known");
  assert.equal(windowObservationState({ resetsAt: new Date(NOW).toISOString(), observedAt: new Date(NOW).toISOString() }, NOW), "expired");
  assert.equal(windowObservationState({ observedAt: "invalid" }, NOW), "last-known");
});

test("unconfirmed collection identities hide email and use a valid observation fallback", () => {
  const observedAt = new Date(NOW - 10_000).toISOString();
  const view = buildSnapshotView(snapshotText([{
    ...account({
      id: "profile-bound",
      email: "synthetic@example.test",
      windows: [{
        ...window({ id: "session", kind: "session", label: "Sessão", usedPercent: 40 }),
        source: "claude-statusline",
        sourceEventAt: "invalid",
        observedAt,
      }],
    }),
    collection: {},
  }]), NOW);

  assert.equal(view.accounts[0].email, undefined);
  assert.equal(windowObservationState(view.accounts[0].windows[0], NOW), "observed");
});
