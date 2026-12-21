import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";

const appletSource = await readFile(new URL("../cinnamon/applet.js", import.meta.url), "utf8");
const snapshotSource = await readFile(new URL("../shared/snapshot.js", import.meta.url), "utf8");
const cinnamonSettingsSchema = JSON.parse(
  await readFile(new URL("../cinnamon/settings-schema.json", import.meta.url), "utf8"),
);
const cinnamonMetadata = JSON.parse(
  await readFile(new URL("../cinnamon/metadata.json", import.meta.url), "utf8"),
);

function makeHarness(initialSnapshot, { width = 1200, height = 760, scale = 1, dockHeight = 0 } = {}) {
  let nextSourceId = 1;
  const sources = new Map();
  const removedSources = [];
  const subprocesses = [];
  const requests = [];
  let refreshResult = null;
  const notifications = [];
  const launchedCommands = [];
  const hotkeyRegistrations = [];
  const removedHotkeys = [];
  const hotkeys = new Map();
  const monitor = {
    connect(signal, callback) {
      assert.equal(signal, "changed");
      this.changed = callback;
      return 23;
    },
    disconnect(handlerId) {
      this.disconnectedHandlerId = handlerId;
    },
    cancel() {
      this.cancelled = true;
    },
    emit(changedPath, otherPath = null) {
      const file = (filePath) => filePath === null ? null : { get_path: () => filePath };
      this.changed(this, file(changedPath), file(otherPath));
    },
  };
  const cacheDirectory = "/tmp/opencode-cinnamon-test/ai-limits-widget";
  let settings = null;
  let snapshot = initialSnapshot;
  let forcedOAuthRequest = null;
  let panelIconSize = 24;

  class Widget {
    constructor(properties = {}) {
      this.properties = properties;
      this.clutter_text = { set_markup: (markup) => { this.markup = markup; } };
      this.children = [];
      this.reactive = properties.reactive;
    }

    add(child, options) {
      this.children.push(child);
      if (options) child.layoutOptions = options;
    }

    set_child(child) {
      this.children = [child];
    }
    add_actor(child) { this.children.push(child); }
    set_policy(horizontal, vertical) { this.policy = [horizontal, vertical]; }

    get_vscroll_bar() {
      this.adjustment ||= { value: 0, get_value() { return this.value; }, set_value(value) { this.value = value; } };
      return { get_adjustment: () => this.adjustment };
    }

    set_text(text) { this.properties.text = text; }
    queue_repaint() { this.repaintQueued = true; }

    set_size(width, height) {
      this.size = [width, height];
    }

    connect(signal, callback) {
      this.handlers = this.handlers || new Map();
      this.handlers.set(signal, callback);
    }

    emit(signal) {
      return this.handlers?.get(signal)?.(this, {});
    }

    change_style_pseudo_class(name, enabled) {
      this.pseudoClasses = this.pseudoClasses || new Map();
      this.pseudoClasses.set(name, enabled);
    }

    click() {
      if (this.reactive !== false)
        this.handlers?.get("clicked")?.();
    }

    set_style(style) {
      this.style = style;
    }

    get_theme_node() {
      return {
        get_max_width: () => width,
        get_max_height: () => height,
        get_horizontal_padding: () => this.style === "padding: 16px 6px 16px 16px; spacing: 8px;" ? 22 * scale : 0,
        get_vertical_padding: () => this.style === "padding: 16px 6px 16px 16px; spacing: 8px;" ? 32 * scale : 0,
        get_margin: () => 0,
        get_length: () => this.style === "padding: 16px 6px 16px 16px; spacing: 8px;" ? 8 * scale : 0,
      };
    }

    get_preferred_height() { return [0, 64 * scale]; }

    remove_all_children() {
      this.children = [];
    }

    set_icon_size(size) {
      this.iconSize = size;
    }

    add_style_class_name(styleClass) {
      this.styleClasses = [...(this.styleClasses || []), styleClass];
    }
  }

  class MenuItem {
    constructor(text) {
      this.text = text;
      this.sensitive = true;
      this.handlers = new Map();
      this.actor = {
        styleClasses: [],
        add_style_class_name(styleClass) { this.styleClasses.push(styleClass); },
        set_style(style) { this.style = style; },
      };
      this.label = { set_style(style) { this.style = style; }, set_text: (text) => { this.text = text; } };
    }

    connect(signal, callback) {
      this.handlers.set(signal, callback);
    }

    setSensitive(sensitive) {
      this.sensitive = sensitive;
    }

    activate() {
      if (this.sensitive)
        this.handlers.get("activate")?.();
    }
  }

  class Menu {
    constructor() {
      this.items = [];
      this.actor = new Widget();
      this.box = new Widget();
    }

    setMaxHeight() { this.sized = true; }

    addMenuItem(item) {
      this.items.push(item);
    }

    removeAll() {
      this.items = [];
    }

    toggle() {
      this.toggled = !this.toggled;
    }
  }

  class BaseMenuItem {
    constructor() {
      this.isCustomMenuItem = true;
      this.children = [];
      this.actor = {
        children: this.children,
        get_theme_node: () => new Widget().get_theme_node(),
        get_preferred_height: () => [0, 64 * scale],
        styleClasses: [],
        add_style_class_name(styleClass) { this.styleClasses.push(styleClass); },
        set_style(style) { this.style = style; },
      };
    }

    addActor(child) {
      this.children.push(child);
    }
  }

  const schedule = (duration, callback) => {
    const id = nextSourceId++;
    sources.set(id, { duration, callback });
    return id;
  };
  const GLib = {
    markup_escape_text: (value, length) => {
      assert.equal(length, -1);
      return value.replaceAll("&", "&amp;").replaceAll("<", "&lt;");
    },
    PRIORITY_DEFAULT: 0,
    SOURCE_REMOVE: false,
    SOURCE_CONTINUE: true,
    get_user_config_dir: () => "/config",
    get_user_cache_dir: () => "/tmp/opencode-cinnamon-test",
    uuid_string_random: () => "77b91a3e-c426-4c24-99c6-876bf5162d8f",
    Bytes: class { constructor(value) { this.value = value; } },
    build_filenamev: (parts) => path.posix.join(...parts),
    mkdir_with_parents: () => true,
    file_set_contents: (_filePath, contents) => { forcedOAuthRequest = contents; return true; },
    timeout_add: (_priority, milliseconds, callback) => schedule(milliseconds, callback),
    timeout_add_seconds: (_priority, seconds, callback) => schedule(seconds, callback),
    source_remove: (id) => {
      removedSources.push(id);
      sources.delete(id);
      return true;
    },
    file_get_contents: (filePath) => {
      if (filePath === "/config/ai-limits-monitor-linux/settings.json")
        return settings === null ? [false, null] : [true, new TextEncoder().encode(settings)];
      if (filePath.endsWith(".force-oauth"))
        return [forcedOAuthRequest !== null, forcedOAuthRequest === null ? null : new TextEncoder().encode(forcedOAuthRequest)];
      return snapshot === null ? [false, null] : [true, new TextEncoder().encode(JSON.stringify(snapshot))];
    },
    unlink: (filePath) => {
      assert.ok(filePath.endsWith(".force-oauth"));
      forcedOAuthRequest = null;
      return 0;
    },
  };
  const Gio = {
    Credentials: { new: () => ({ get_unix_user: () => 1000 }) },
    FileQueryInfoFlags: { NOFOLLOW_SYMLINKS: 1 },
    FileType: { DIRECTORY: 1, REGULAR: 2 },
    IOErrorEnum: { NOT_FOUND: 1 },
    FileCreateFlags: { PRIVATE: 1, REPLACE_DESTINATION: 2 },
    FileMonitorFlags: { WATCH_MOVES: 1 },
    SubprocessFlags: { NONE: 0 },
    FileIcon: class {
      constructor(properties) {
        this.file = properties.file;
      }
    },
    File: {
      new_for_path: (filePath) => ({
        get_child(name) {
          const childPath = path.posix.join(filePath, name);
          return Gio.File.new_for_path(childPath);
        },
        query_info: () => {
          const resultFile = filePath.endsWith('.result.json');
          if (resultFile && !refreshResult) throw { matches: () => true };
          return { get_is_symlink: () => false, get_file_type: () => resultFile ? 2 : 1, get_size: () => 100, get_attribute_uint32: (name) => name === 'unix::uid' ? 1000 : resultFile ? 0o600 : 0o700 };
        },
        load_contents: () => [true, new TextEncoder().encode(JSON.stringify(refreshResult))],
        replace_contents_bytes_async(bytes, _etag, _backup, _flags, _cancel, callback) {
          requests.push(JSON.parse(new TextDecoder().decode(bytes.value)));
          callback({ replace_contents_finish: () => true }, {});
        },
        monitor_directory: (flags, cancellable) => {
          assert.equal(filePath, cacheDirectory);
          assert.equal(flags, Gio.FileMonitorFlags.WATCH_MOVES);
          assert.equal(cancellable, null);
          return monitor;
        },
      }),
    },
    file_new_for_path: (filePath) => ({ path: filePath }),
    Subprocess: {
      new: (command, flags) => {
        const process = {
          command,
          flags,
          wait_check_async(_cancellable, callback) {
            this.completion = callback;
          },
          wait_check_finish(result) {
            if (result instanceof Error)
              throw result;
            return result;
          },
        };
        subprocesses.push(process);
        return process;
      },
    },
  };
  const Applet = {
    AllowedLayout: { HORIZONTAL: 0 },
    Applet: class {
      constructor() {
        this.actor = new Widget();
        this._uuid = "ai-limits-widget@vlduggen";
        this.instance_id = 1;
      }

      setAllowedLayout() {}
      set_applet_tooltip(text) { this.tooltip = text; }
      getPanelIconSize() { return panelIconSize; }
    },
    AppletPopupMenu: class extends Menu {},
  };
  const PopupMenu = {
    PopupMenuItem: MenuItem,
    PopupBaseMenuItem: BaseMenuItem,
    PopupMenuManager: class {
      constructor(applet) {
        this.applet = applet;
      }

      addMenu() {}
    },
    PopupSeparatorMenuItem: class {},
  };
  const Settings = { AppletSettings: class {
    constructor(applet) {
      this.applet = applet;
      this.bindings = new Map();
      this.values = {
        "open-menu-hotkey": cinnamonSettingsSchema["open-menu-hotkey"].default,
      };
    }

    bind(key, property, callback) {
      this.applet[property] = this.values[key] ?? cinnamonSettingsSchema[key].default;
      this.bindings.set(key, { property, callback });
    }

    set(key, value) {
      this.values[key] = value;
      const binding = this.bindings.get(key);
      this.applet[binding.property] = value;
      binding.callback?.call(this.applet, value);
    }

    finalize() {
      this.finalized = true;
    }
  } };
  const Tooltips = { Tooltip: class {
    constructor(actor, text) {
      this.actor = actor;
      this.text = text;
      this._tooltip = new Widget();
      this._tooltip.clutter_text = {};
    }
    destroy() { this.destroyed = true; }
    set_text(text) { this.text = text; }
  } };
  const Util = { spawn: (command) => launchedCommands.push(command) };
  const Main = {
    layoutManager: { primaryMonitor: { height: 800 }, findMonitorForActor: () => ({ index: 0 }) },
    notify: (title, body) => notifications.push({ title, body }),
    keybindingManager: {
      addXletHotKey(applet, name, accelerator, callback) {
        for (const [key, binding] of hotkeys) {
          if (binding.applet === applet && binding.name === name)
            hotkeys.delete(key);
        }
        hotkeyRegistrations.push({ applet, name, accelerator });
        if (!accelerator) return false;
        hotkeys.set(name, { applet, name, accelerator, callback });
        return true;
      },
      removeXletHotKey(applet, name) {
        removedHotkeys.push({ applet, name });
        const binding = hotkeys.get(name);
        if (binding?.applet === applet)
          hotkeys.delete(name);
      },
    },
  };
  const St = {
    BoxLayout: Widget,
    Icon: Widget,
    Label: Widget,
    Button: Widget,
    Widget,
    DrawingArea: Widget,
    ScrollView: Widget,
    PolicyType: { NEVER: 0, AUTOMATIC: 1 },
    IconType: { FULLCOLOR: 1, SYMBOLIC: 2 },
    Align: { MIDDLE: "middle", END: "end" },
    Side: { TOP: 0, RIGHT: 1, BOTTOM: 2, LEFT: 3 },
  };
  const ByteArray = { toString: (bytes) => new TextDecoder().decode(bytes), fromString: (text) => new TextEncoder().encode(text) };

  const sourceWithoutImports = appletSource.replace(/^const \w+ = imports\..*;\n/gm, "");
  const AiLimitsApplet = new Function(
    "Applet", "PopupMenu", "Settings", "Tooltips", "Util", "Main", "GLib", "Gio", "St", "ByteArray", "global",
    `${sourceWithoutImports}\nreturn AiLimitsApplet;`,
  )(Applet, PopupMenu, Settings, Tooltips, Util, Main, GLib, Gio, St, ByteArray, {
    ui_scale: scale,
    workspace_manager: { get_active_workspace: () => ({
      get_work_area_for_monitor: () => ({ height: height - dockHeight }),
    }) },
  });
  // Share the test realm's Date so mocked clocks also reach the shared model.
  const snapshotContext = { Date };
  vm.runInNewContext(snapshotSource, snapshotContext);

  return {
    AiLimitsApplet,
    cacheDirectory,
    hotkeyRegistrations,
    hotkeys,
    launchedCommands,
    monitor,
    notifications,
    requests,
    removedHotkeys,
    removedSources,
    sources,
    subprocesses,
    schedule,
    setAppletSetting(applet, key, value) { applet.settings.set(key, value); },
    setPanelIconSize(value) { panelIconSize = value; },
    setSettings(text) { settings = text; },
    setSnapshot(value) { snapshot = value; },
    setRefreshResult(value) { refreshResult = value; },
    get forcedOAuthRequest() { return forcedOAuthRequest; },
    snapshotModel: snapshotContext.AiLimitsSnapshot,
  };
}

function makeSnapshot(createdAt = new Date().toISOString()) {
  const resetsAt = new Date(Date.now() + 3 * 60 * 60 * 1000).toISOString();
  return {
    version: 1,
    createdAt,
    accounts: [
      {
        id: "claude-personal",
        label: "Claude pessoal",
        provider: "claude",
        status: "ok",
        displayMode: "remaining",
        plan: "Pro",
        email: "claude@example.test",
        windows: [{
          id: "session",
          kind: "session",
          label: "Sessão",
          usedPercent: 40,
          remainingPercent: 60,
          resetsAt,
          windowDurationMins: 5 * 60,
        }],
      },
      {
        id: "codex-error",
        label: "Codex trabalho",
        provider: "codex",
        status: "error",
        displayMode: "used",
        plan: "Plus",
        error: "Rate limit; tente novamente mais tarde.",
        windows: [],
      },
    ],
  };
}

function createApplet(harness) {
  return new harness.AiLimitsApplet(
    { path: "/tmp/test-applet", uuid: "ai-limits-widget@vlduggen" },
    "horizontal",
    24,
    1,
    harness.snapshotModel,
  );
}

function collectMenuTexts(items) {
  const texts = [];
  const visit = (node) => {
    if (typeof node.text === "string") texts.push(node.text);
    if (typeof node.properties?.text === "string") texts.push(node.properties.text);
    for (const child of node.children || []) visit(child);
  };
  items.forEach(visit);
  return texts;
}

function collectMenuWidgets(items) {
  const widgets = [];
  const visit = (node) => {
    widgets.push(node);
    for (const child of node.children || []) visit(child);
  };
  items.forEach(visit);
  return widgets;
}

function findHeaderAction(applet, accessibleName) {
  return collectMenuWidgets(applet.menu.items).find((widget) =>
    widget.properties?.style_class === "ai-limits-header-action"
    && widget.properties.accessible_name === accessibleName);
}

function findMenuLabel(applet, text) {
  return collectMenuWidgets(applet.menu.items).find((widget) => widget.properties?.text === text);
}

test("Cinnamon menu hotkey defaults to an ABNT2-friendly combo and can be changed", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  const hotkeySetting = cinnamonSettingsSchema["open-menu-hotkey"];

  assert.equal(hotkeySetting.type, "keybinding");
  assert.equal(hotkeySetting.default, "<Super><Alt>a");
  assert.ok(cinnamonSettingsSchema.layout.main.sections.includes("keyboard"));
  assert.equal(cinnamonMetadata["external-configuration-app"], undefined);

  const initialBinding = harness.hotkeys.get("open-menu");
  assert.equal(initialBinding.accelerator, "<Super><Alt>a");
  initialBinding.callback();
  assert.equal(applet.menu.toggled, true);

  harness.setAppletSetting(applet, "open-menu-hotkey", "<Control><Alt>m");
  const changedBinding = harness.hotkeys.get("open-menu");
  assert.equal(changedBinding.accelerator, "<Control><Alt>m");
  changedBinding.callback();
  assert.equal(applet.menu.toggled, false);

  harness.setAppletSetting(applet, "open-menu-hotkey", "");
  assert.equal(harness.hotkeys.has("open-menu"), false);

  applet.on_applet_removed_from_panel();
  assert.equal(applet.settings.finalized, true);
  assert.ok(harness.removedHotkeys.some((binding) => binding.name === "open-menu"));
});

test("Cinnamon panel and menu show provider errors and use the GNOME refresh actions", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  const initialTooltips = [...applet.headerTooltips];

  assert.deepEqual(applet.content.children.map(group => group.children[1].children[0].properties.text), [
    "CP 60%",
    "CT --% (erro)",
  ]);
  assert.ok(collectMenuTexts(applet.menu.items).includes("Rate limit; tente novamente mais tarde."));
  const refreshButton = findHeaderAction(applet, "Atualizar agora");
  const configureButton = findHeaderAction(applet, "Configurar…");
  assert.ok(refreshButton);
  assert.ok(configureButton);
  assert.deepEqual(refreshButton.size, [32, 32]);
  assert.deepEqual(configureButton.size, [32, 32]);
  const buttonLayout = {
    x_align: "middle",
    x_fill: false,
    y_align: "middle",
    y_fill: false,
  };
  assert.deepEqual(refreshButton.layoutOptions, buttonLayout);
  assert.deepEqual(configureButton.layoutOptions, buttonLayout);
  assert.match(refreshButton.style, /min-height: 32px; max-height: 32px/);
  assert.match(refreshButton.style, /min-width: 32px; max-width: 32px/);
  assert.match(refreshButton.style, /background-color: transparent/);
  const refreshIcon = refreshButton.children[0];
  assert.equal(refreshIcon.style, "color: #cbd2d9;");
  refreshButton.emit("enter-event");
  assert.match(refreshButton.style, /background-color: rgba\(128, 128, 128, 0\.32\)/);
  assert.equal(refreshIcon.style, "color: #ffffff;");
  refreshButton.emit("leave-event");
  assert.match(refreshButton.style, /background-color: transparent/);
  assert.equal(refreshIcon.style, "color: #cbd2d9;");
  assert.equal(applet.menu.items.some((item) =>
    item.text === "Atualizar agora" || item.text === "Configurar…"), false);

  configureButton.click();
  assert.deepEqual(harness.launchedCommands, [["python3", "/tmp/test-applet/configure.py"]]);

  applet.refresh();
  assert.ok(initialTooltips.every((tooltip) => !tooltip.destroyed));
  const currentTooltips = [...applet.headerTooltips];

  applet.on_applet_removed_from_panel();
  assert.ok(currentTooltips.every((tooltip) => tooltip.destroyed));
});

test("Cinnamon groups labels, keeps error tooltips and changes only the panel on refresh", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[1].provider = "claude";
  snapshot.accounts[0].windows.push({
    id: "w", kind: "weekly", label: "Semanal", usedPercent: 75, remainingPercent: 25,
  });
  const harness = makeHarness(snapshot);
  const applet = createApplet(harness);
  const cards = applet.accountCards;
  for (const [mode, expected] of [
    ["full", ["CP 60\u2009·\u200925%", "CT --% (erro)"]],
    ["max", ["CP 25%", "CT --% (erro)"]],
    ["summary", ["25% restante ×2 !"]],
    ["invalid", ["CP 60\u2009·\u200925%", "CT --% (erro)"]],
  ]) {
    harness.setSettings(JSON.stringify({ panelMode: mode }));
    applet.refresh();
    assert.equal(applet.content.children.length, 1);
    const [icon, { children: accountWidgets }] = applet.content.children[0].children;
    const labels = accountWidgets.filter(widget => widget.properties.style_class !== "ai-limits-account-separator");
    assert.equal(accountWidgets.length - labels.length, expected.length - 1);
    const percent = '<span alpha="45%">%</span>';
    if (expected.length === 1) {
      assert.equal(labels[0].markup, expected[0].replace("%", percent));
    } else {
      const [initials, ...value] = expected[0].split(" ");
      const valueMarkup = value.join(" ").replace(/[·%]/g, character => `<span alpha="45%">${character}</span>`);
      assert.equal(labels[0].markup, `<b>${initials}</b> ${valueMarkup}`);
      const [errorInitials, ...error] = expected[1].split(" ");
      assert.equal(labels[1].markup, `<b>${errorInitials}</b> ${error.join(" ")}`);
    }
    assert.equal(icon.properties.style_class, "ai-limits-panel-icon");
    assert.deepEqual(labels.map(label => label.properties.text), expected);
    const status = applet.tooltip;
    labels.at(-1).emit("enter-event");
    assert.match(applet.tooltip, /Codex trabalho .*Rate limit/);
    labels.at(-1).emit("leave-event");
    assert.equal(applet.tooltip, status);
    assert.equal(applet.accountCards, cards);
    assert.equal(cards.length, 2);
  }
  applet.on_applet_removed_from_panel();
});

test("Cinnamon separates adjacent accounts and escapes panel markup", () => {
  const applet = createApplet(makeHarness(makeSnapshot()));
  const groups = [
    { provider: "claude", entries: [
      { initials: "P", text: "P 31\u2009·\u20095% ~" },
      { initials: "A", text: "A 36\u2009·\u20098% ~ !" },
    ] },
    { provider: "codex", entries: [
      { initials: "&<", text: "&< 30% & <40%" },
      { initials: "CB", text: "CB 50%" },
      { initials: "CC", text: "CC 70% ~ ! (antigo)" },
    ] },
  ];
  applet.renderPanel(groups, "");

  const [claude, codex] = applet.content.children;
  const [, claudeAccounts] = claude.children;
  const [personal, claudeSeparator, alternate] = claudeAccounts.children;
  assert.equal(claudeAccounts.children.length, 3);
  assert.equal(claudeSeparator.properties.style_class, "ai-limits-account-separator");
  assert.match(personal.markup, / ~$/);
  assert.match(alternate.markup, / ~ !$/);
  const [, codexAccounts] = codex.children;
  const [first, separator, second, anotherSeparator, third] = codexAccounts.children;
  assert.equal(codexAccounts.children.length, 5);
  assert.equal(separator.properties.style_class, "ai-limits-account-separator");
  assert.equal(anotherSeparator.properties.style_class, "ai-limits-account-separator");
  assert.match(claudeSeparator.properties.style, /min-width: 1px; width: 1px;/);
  assert.deepEqual(separator.layoutOptions, { y_align: "middle", y_fill: false });
  assert.equal(first.markup, '<b>&amp;&lt;</b> 30<span alpha="45%">%</span> &amp; &lt;40%');
  assert.equal(second.markup, '<b>CB</b> 50<span alpha="45%">%</span>');
  assert.equal(third.markup, '<b>CC</b> 70<span alpha="45%">%</span> ~ ! (antigo)');
  applet.on_applet_removed_from_panel();
});

test("Cinnamon panel uses GNOME spacing, icon size, and centered labels", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);

  assert.equal(applet.content.style, "spacing: 14px;");
  assert.equal(applet.content.children.length, 2);
  const [group] = applet.content.children;
  const [icon, accounts] = group.children;
  const [label] = accounts.children;
  assert.equal(group.style, "spacing: 4px; padding-top: 2px; padding-bottom: 2px; font-weight: normal;");
  assert.equal(accounts.properties.style, "spacing: 5px;");
  assert.equal(icon.properties.style, "padding: 0; margin: 0;");
  assert.equal(icon.properties.icon_size, 18);
  assert.equal(icon.iconSize, 18);
  assert.equal(icon.properties.style_class, "ai-limits-panel-icon");
  assert.equal(icon.properties.y_align, "middle");
  assert.equal(label.properties.style_class, undefined);
  assert.equal(label.properties.y_align, "middle");

  harness.setPanelIconSize(16);
  applet.on_panel_icon_size_changed();
  assert.equal(icon.iconSize, 12);

  applet.on_applet_removed_from_panel();
});

test("Cinnamon menu renders account cards with current limits, reset times, and errors", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].resetsAt = new Date(Date.now() + 27 * 60 * 60_000).toISOString();
  const harness = makeHarness(snapshot);
  const applet = createApplet(harness);
  const texts = collectMenuTexts(applet.menu.items);
  const widgets = collectMenuWidgets(applet.menu.items);
  const progressBars = widgets.filter((widget) => widget.properties?.style_class === "ai-limits-progress");
  const cards = applet.menu.items.filter((item) => item.isCustomMenuItem);

  assert.equal(cards.length, 2); // Header and scrollable account area.
  assert.ok(texts.includes("AI Limits"));
  assert.ok(texts.includes("Claude"));
  assert.ok(texts.includes("Codex"));
  assert.ok(texts.includes("Claude pessoal"));
  assert.ok(texts.includes("Pro"));
  assert.ok(texts.includes("Sessão (5 h)"));
  assert.ok(texts.includes("60% restante"));
  const resetDate = new Date(snapshot.accounts[0].windows[0].resetsAt).toLocaleString("pt-BR", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
  assert.ok(texts.some((text) => text.startsWith(`Redefine em ${resetDate}`)));
  assert.ok(texts.includes("Rate limit; tente novamente mais tarde."));
  assert.equal(progressBars.length, 1);
  assert.equal(progressBars[0].fraction, 0.6);
  assert.match(findMenuLabel(applet, "AI Limits").style, /color: #ffffff/);
  assert.match(findMenuLabel(applet, "Claude pessoal").style, /color: #f5f6f7/);
  assert.match(
    findMenuLabel(applet, "claude@example.test").style,
    /color: #dce2e8/,
  );
  assert.match(
    findMenuLabel(applet, "Sessão (5 h)").style,
    /color: #f1f3f5/,
  );
  assert.equal(texts.some((text) => /reset available|reset disponível|\bRU\b|\bEN\b/i.test(text)), false);

  applet.on_applet_removed_from_panel();
});

test("Cinnamon account cards display plan names in title case", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].plan = "claude_pro";
  snapshot.accounts[1].plan = "plus";
  const applet = createApplet(makeHarness(snapshot));
  const texts = collectMenuTexts(applet.menu.items);

  assert.ok(texts.includes("Claude Pro"));
  assert.ok(texts.includes("Plus"));

  applet.on_applet_removed_from_panel();
});

test("Cinnamon menu shows the source and age of current account readings", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].checkedAt = new Date(Date.now() - 10 * 60_000).toISOString();
  snapshot.accounts[0].source = "statusLine";
  const applet = createApplet(makeHarness(snapshot));
  const texts = collectMenuTexts(applet.menu.items);

  assert.ok(texts.some((text) => text.includes("Fonte: status line local · leitura há 10min")));
  assert.equal(texts.some((text) => text.includes("(antiga)")), false);

  applet.on_applet_removed_from_panel();
});

test("Cinnamon bounds the account area and identifies the age of each observation", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].source = "claude-statusline";
  snapshot.accounts[0].windows[0].observedAt = new Date(Date.now() - 10 * 60_000).toISOString();
  snapshot.accounts[1].error = "Erro longo ".repeat(1000);
  const applet = createApplet(makeHarness(snapshot));
  applet.menu.setMaxHeight();
  const scroll = collectMenuWidgets(applet.menu.items).find(widget => widget.policy);
  assert.equal(applet.menu.sized, true);
  assert.match(scroll.style, /max-height: 656px; min-width: 450px; max-width: 450px/);
  assert.deepEqual(scroll.policy, [0, 1]);
  assert.equal(scroll.properties.overlay_scrollbars, true);
  assert.equal(applet.menu.box.style, "padding: 16px 6px 16px 16px; spacing: 8px;");
  assert.equal(scroll.children[0].style, "spacing: 8px; padding-right: 10px;");
  const accountItems = scroll.children[0].children;
  assert.equal(accountItems.length, 2);
  // Keep Cinnamon's PopupBaseMenuItem wrapper: its preferred-height contract
  // prevents ScrollView from allocating only the card's compressed minimum.
  assert.ok(accountItems.every(item => item.children.length === 1 &&
    /margin: 0;/.test(item.style) &&
    item.children[0].properties.vertical === true &&
    /border-radius: 14px/.test(item.children[0].style)));
  assert.ok(collectMenuTexts(applet.menu.items).some(text =>
    text.includes("último dado há 10min")));
  assert.ok(applet.detailTooltips.some(tooltip => tooltip.text.includes("Fonte: Claude · sessão local") && tooltip.text.includes("há 10min")));
  assert.ok(findHeaderAction(applet, "Atualizar agora"));
  applet.on_applet_removed_from_panel();
});

test("Cinnamon popup follows the available monitor bounds at different UI scales", () => {
  for (const bounds of [
    { width: 300, height: 400, scale: 1 },
    { width: 600, height: 800, scale: 2 },
    { width: 240, height: 60, scale: 1 },
  ]) {
    const applet = createApplet(makeHarness(makeSnapshot(), bounds));
    applet.menu.setMaxHeight();
    const scroll = collectMenuWidgets(applet.menu.items).find(widget => widget.policy);
    const expectedHeight = Math.max(0, Math.floor(bounds.height / bounds.scale - 104));
    const contentWidth = Math.min(450, Math.floor(bounds.width / bounds.scale - 22));
    assert.equal(scroll.style, `max-height: ${expectedHeight}px; min-width: ${contentWidth}px; max-width: ${contentWidth}px;`);
    assert.match(applet.menuHeader.style, new RegExp(`max-width: ${contentWidth - 10}px`));
    assert.doesNotMatch(scroll.style, /(?:^|; )(?:(?:min-)?height|width):/);
    applet.menu.isOpen = true;
    applet.refresh();
    assert.equal(applet.accountScroll.style, scroll.style);
    applet.on_applet_removed_from_panel();
  }
});

test("Cinnamon popup is as wide as the applet that opens it, up to the shared limit", () => {
  for (const [appletWidth, contentWidth] of [[300, 450], [537, 515], [1200, 600]]) {
    const applet = createApplet(makeHarness(makeSnapshot(), { width: 1920, height: 1080, scale: 1 }));
    applet.actor.width = appletWidth;
    applet.menu.setMaxHeight();
    // The applet stub's popup adds 22px of insets around the card list.
    assert.match(applet.accountScroll.style, new RegExp(`min-width: ${contentWidth}px; max-width: ${contentWidth}px;`));
    assert.match(applet.menuHeader.style, new RegExp(`max-width: ${contentWidth - 10}px`));
    applet.on_applet_removed_from_panel();
  }
});

test("Cinnamon popup stops above a dock that reserves screen space", () => {
  const applet = createApplet(makeHarness(makeSnapshot(), { dockHeight: 80 }));
  applet.menu.setMaxHeight();
  assert.match(applet.accountScroll.style, /max-height: 576px;/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon menu distinguishes a carried reset from the Desktop percentage source", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].source = "desktop";
  snapshot.accounts[0].windows[0].resetSource = "oauth";
  snapshot.accounts[0].windows[0].resetCheckedAt = new Date(Date.now() - 5 * 60_000).toISOString();
  const applet = createApplet(makeHarness(snapshot));
  const resetText = applet.detailTooltips
    .find((tooltip) => tooltip.text.includes("reset OAuth lido há 5min"));

  assert.ok(resetText);

  applet.on_applet_removed_from_panel();
});

test("Cinnamon quota rows show one compact detail line and keep full diagnostics in tooltips", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].resetsAt = new Date(Date.now() + 27 * 60 * 60_000).toISOString();
  snapshot.accounts[0].windows[0].source = "claude-sdk";
  snapshot.accounts[0].windows[0].observedAt = new Date(Date.now() - 30_000).toISOString();
  const harness = makeHarness(snapshot);
  const applet = createApplet(harness);
  const tooltip = applet.detailTooltips[0];
  const row = tooltip.actor;
  assert.equal(row.children.length, 3); // Title/percent, progress bar, compact detail.
  const detail = row.children[2].properties.text;
  const resetDate = new Date(snapshot.accounts[0].windows[0].resetsAt).toLocaleString("pt-BR", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
  assert.ok(detail.startsWith(`Redefine em ${resetDate} · leitura há `));
  assert.doesNotMatch(detail, /CLI|SDK|RPC|Observado|observado/);
  assert.match(tooltip.text, /Fonte: Claude · consulta oficial/);
  assert.equal(tooltip.text.split("\n").length, 3);
  assert.match(tooltip.text, /\nLeitura: há /);
  assert.match(tooltip.text, /\nReset: Redefine em 1d 3h/);
  assert.ok(!tooltip.text.includes(resetDate));
  assert.doesNotMatch(tooltip.text, /SDK|RPC|medição do provedor/);
  assert.match(tooltip._tooltip.style, /max-width: 340px/);
  assert.match(tooltip._tooltip.style, /text-align: left/);
  assert.equal(tooltip._tooltip.clutter_text.line_wrap, true);
  assert.match(row.accessible_name, /consulta SDK/);
  applet.refresh();
  assert.notEqual(tooltip.destroyed, true);
  const currentTooltips = [...applet.detailTooltips];
  applet.on_applet_removed_from_panel();
  assert.ok(currentTooltips.every(item => item.destroyed));
});

test("Cinnamon refresh updates an open menu without replacing tooltips, focus targets or scroll", () => {
  const snapshot = makeSnapshot();
  const harness = makeHarness(snapshot);
  const applet = createApplet(harness);
  applet.menu.isOpen = true;
  const scroll = applet.accountScroll;
  const adjustment = scroll.get_vscroll_bar().get_adjustment();
  adjustment.set_value(180);
  const headerTooltips = [...applet.headerTooltips];
  const tooltip = applet.detailTooltips[0];
  tooltip.visible = true;
  const row = tooltip.actor;
  const progress = row.children[1];
  const configureButton = findHeaderAction(applet, "Configurar…");
  configureButton.emit("key-focus-in");
  const rowChildCount = row.children.length;
  const originalItems = [...applet.menu.items];

  snapshot.accounts[0].label = "Conta atualizada";
  snapshot.accounts[0].windows[0].remainingPercent = 25;
  snapshot.accounts[0].windows[0].usedPercent = 75;
  snapshot.accounts[0].windows[0].source = "claude-sdk";
  snapshot.accounts[0].windows[0].observedAt = new Date(Date.now() - 10 * 60_000).toISOString();
  harness.setSnapshot(snapshot);
  applet.refresh();
  applet.refresh();

  assert.equal(applet.accountScroll, scroll);
  assert.equal(adjustment.get_value(), 180);
  assert.deepEqual(applet.menu.items, originalItems);
  assert.deepEqual(applet.headerTooltips, headerTooltips);
  assert.equal(findHeaderAction(applet, "Configurar…"), configureButton);
  assert.equal(configureButton.aiLimitsFocused, true);
  assert.equal(applet.detailTooltips[0], tooltip);
  assert.notEqual(tooltip.destroyed, true);
  assert.equal(tooltip.visible, true);
  assert.match(tooltip.text, /Claude · consulta oficial/);
  assert.match(tooltip.text, /há 10min/);
  assert.match(row.accessible_name, /consulta SDK/);
  assert.equal(row.children.length, rowChildCount);
  assert.equal(progress.fraction, 0.25);
  assert.equal(progress.repaintQueued, true);
  assert.ok(findMenuLabel(applet, "25% restante"));
  assert.ok(findMenuLabel(applet, "Conta atualizada"));
  applet.on_applet_removed_from_panel();
  assert.equal(tooltip.destroyed, true);
});

test("Cinnamon rebuilds changed account layouts and handles empty snapshots", () => {
  const snapshot = makeSnapshot();
  const harness = makeHarness(snapshot);
  const applet = createApplet(harness);
  applet.menu.isOpen = true;
  applet.accountScroll.get_vscroll_bar().get_adjustment().set_value(100);
  const tooltip = applet.detailTooltips[0];
  snapshot.accounts[0].windows.push({ ...snapshot.accounts[0].windows[0], id: "weekly", label: "Semanal" });
  harness.setSnapshot(snapshot);
  applet.refresh();
  assert.equal(tooltip.destroyed, true);
  assert.equal(applet.detailTooltips.length, 2);
  assert.equal(applet.accountScroll.get_vscroll_bar().get_adjustment().get_value(), 100);
  applet.refresh();
  assert.equal(applet.detailTooltips.length, 2);

  harness.setSnapshot(null);
  applet.refresh();
  applet.refresh();
  assert.equal(applet.accountScroll, null);
  assert.ok(applet.emptyMenuItem);
  harness.setSnapshot(makeSnapshot());
  applet.refresh();
  assert.ok(applet.accountScroll);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon progress bars and percentages use the provider section color", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[1].status = "ok";
  delete snapshot.accounts[1].error;
  snapshot.accounts[1].windows = [{ ...snapshot.accounts[0].windows[0] }];
  const applet = createApplet(makeHarness(snapshot));
  const bars = collectMenuWidgets(applet.menu.items).filter(widget => widget.properties?.style_class === "ai-limits-progress");
  assert.equal(bars.length, 2);
  const colors = ["#f47b53", "#10a37f"];
  bars.forEach((bar, index) => {
    let paintedColor;
    bar.get_context = () => ({
      setSourceRGBA: (...color) => { paintedColor = color; },
      arc() {}, lineTo() {}, closePath() {}, fill() {}, $dispose() {},
    });
    bar.get_surface_size = () => [100, 6];
    bar.emit("repaint");
    const color = colors[index];
    assert.deepEqual(paintedColor, [
      parseInt(color.slice(1, 3), 16) / 255,
      parseInt(color.slice(3, 5), 16) / 255,
      parseInt(color.slice(5, 7), 16) / 255, 1,
    ]);
  });
  assert.match(findMenuLabel(applet, "60% restante").style, /color: #f47b53/);
  assert.match(findMenuLabel(applet, "40% usado").style, /color: #10a37f/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon shows today's reset as Hoje às in local time", (context) => {
  context.mock.timers.enable({ apis: ["Date"], now: new Date(2026, 10, 11, 10, 0).getTime() });
  const snapshot = makeSnapshot();
  const applet = createApplet(makeHarness(snapshot));
  const tooltip = applet.detailTooltips[0];
  assert.equal(tooltip.actor.children[2].properties.text, "Hoje às 13:00");
  assert.match(tooltip.text, /Reset: Redefine em 3h/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon keeps the date for resets on the next local day", (context) => {
  context.mock.timers.enable({ apis: ["Date"], now: new Date(2026, 10, 11, 23, 0).getTime() });
  const snapshot = makeSnapshot();
  const applet = createApplet(makeHarness(snapshot));
  const resetDate = new Date(snapshot.accounts[0].windows[0].resetsAt).toLocaleString("pt-BR", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
  assert.equal(applet.detailTooltips[0].actor.children[2].properties.text, `Redefine em ${resetDate}`);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon reset tooltips include days, hours and minutes", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].resetsAt = new Date(
    Date.now() + (2 * 24 * 60 + 3 * 60 + 4) * 60_000,
  ).toISOString();
  const applet = createApplet(makeHarness(snapshot));
  assert.match(applet.detailTooltips[0].text, /Reset: Redefine em 2d 3h 4min/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon keeps missing reset information explicit in the row and tooltip", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].resetsAt = null;
  const applet = createApplet(makeHarness(snapshot));
  const tooltip = applet.detailTooltips[0];
  assert.match(tooltip.actor.children[2].properties.text, /^Reset não informado/);
  assert.match(tooltip.text, /Reset: Reset não informado/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon keeps expired reset warnings visible in the compact layout", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].windows[0].observedAt = new Date().toISOString();
  snapshot.accounts[0].windows[0].resetsAt = new Date(Date.now() - 60_000).toISOString();
  const applet = createApplet(makeHarness(snapshot));
  const detail = applet.detailTooltips[0].actor.children[2];
  assert.equal(detail.properties.text, "Reset vencido · aguardando confirmação");
  assert.match(detail.style, /#e5b566/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon menu keeps stale quota values visible beside the source warning", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[0].checkedAt = new Date(Date.now() - 10 * 60_000).toISOString();
  snapshot.accounts[0].source = "statusLine";
  snapshot.accounts[0].stale = true;
  snapshot.accounts[0].error = "OAuth aguardando HTTP 429.";
  const applet = createApplet(makeHarness(snapshot));
  const texts = collectMenuTexts(applet.menu.items);

  assert.ok(texts.includes("OAuth aguardando HTTP 429."));
  assert.ok(texts.some((text) => text.includes("Fonte: status line local") && text.includes("antiga")));
  assert.ok(texts.includes("60% restante · antigo"));
  assert.ok(texts.some((text) => text.endsWith("· antigo")));
  assert.equal(collectMenuWidgets(applet.menu.items)
    .filter((widget) => widget.properties?.style_class === "ai-limits-progress").length, 1);

  applet.on_applet_removed_from_panel();
});

test("Cinnamon explains the retry deadline for a failed account", () => {
  const snapshot = makeSnapshot();
  snapshot.accounts[1].collection = { nextRetryAt: new Date(Date.now() + 4 * 60_000).toISOString() };
  const applet = createApplet(makeHarness(snapshot));
  assert.ok(collectMenuTexts(applet.menu.items).some(text => text.includes("Nova tentativa em") && text.includes("refresh respeita esta espera")));
  applet.on_applet_removed_from_panel();
});

test("Cinnamon manual refresh waits for its correlated result and cleans up its monitor", () => {
  const harness = makeHarness(makeSnapshot("2026-10-26T11:00:00.000Z"));
  const applet = createApplet(harness);
  const refreshButton = findHeaderAction(applet, "Atualizar agora");

  refreshButton.click();
  refreshButton.click();
  assert.equal(harness.requests.length, 1);
  assert.equal(harness.subprocesses.length, 0);
  assert.equal(refreshButton.reactive, false);
  assert.equal(refreshButton.children[0].style, "color: #8b9299;");

  const targetPath = `${harness.cacheDirectory}/usage.json`;
  harness.monitor.emit(`${harness.cacheDirectory}/other.json`);
  assert.equal(applet.cacheRefreshId, 0);
  harness.setSnapshot(makeSnapshot("2026-10-26T12:00:00.000Z"));
  harness.monitor.emit("/tmp/usage.tmp", targetPath);
  const debounce = harness.sources.get(applet.cacheRefreshId);
  assert.equal(debounce.duration, 150);
  debounce.callback();
  assert.ok(applet.pendingRefresh);
  const resultSnapshot = makeSnapshot("2026-10-26T12:01:00.000Z");
  resultSnapshot.refreshResult = { id: harness.requests[0].id, accounts: [{ outcome: "blocked" }] };
  harness.setSnapshot(resultSnapshot);
  applet.refresh();

  assert.equal(applet.pendingRefresh, null);
  assert.equal(applet.refreshButton.reactive, true);
  assert.equal(harness.notifications[0].title, "Atualização concluída.");
  assert.match(harness.notifications[0].body, /bloqueadas: 1/);

  const pendingRefreshId = applet.timeoutId;
  applet.on_applet_removed_from_panel();
  assert.ok(harness.removedSources.includes(pendingRefreshId));
  assert.equal(harness.monitor.disconnectedHandlerId, 23);
  assert.equal(harness.monitor.cancelled, true);
});

test("Cinnamon manual refresh reports snapshot timeouts", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  const refreshButton = findHeaderAction(applet, "Atualizar agora");

  refreshButton.click();
  assert.equal(harness.sources.get(applet.refreshTimeoutId).duration, 60);
  const timeout = harness.sources.get(applet.refreshTimeoutId);
  timeout.callback();
  assert.equal(applet.pendingRefresh, null);
  assert.equal(harness.notifications[0].title, "A atualização está demorando.");

  applet.on_applet_removed_from_panel();
});

test("Cinnamon reports a correlated error result even without a new snapshot", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  findHeaderAction(applet, "Atualizar agora").click();
  const poll = harness.sources.get(applet.refreshResultPollId);
  assert.equal(poll.callback(), true);
  harness.setRefreshResult({ id: harness.requests[0].id, accounts: [{ accountId: "all", outcome: "error", error: "Pedido recusado pelo coletor." }] });
  assert.equal(poll.callback(), false);
  assert.equal(applet.pendingRefresh, null);
  assert.match(harness.notifications[0].body, /Pedido recusado pelo coletor/);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon offers an explicit service restart without deleting cooldown state", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  findHeaderAction(applet, "Reiniciar serviço de coleta").click();
  assert.deepEqual(harness.subprocesses[0].command, ["systemctl", "--user", "restart", "ai-limits-widget.service"]);
  findHeaderAction(applet, "Reiniciar serviço de coleta").click();
  assert.equal(harness.subprocesses.length, 1);
  harness.subprocesses[0].completion(harness.subprocesses[0], true);
  assert.match(harness.notifications[0].body, /prazos de espera/);
  assert.equal(harness.requests.length, 0);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon reports service restart failures and allows another attempt", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  findHeaderAction(applet, "Reiniciar serviço de coleta").click();
  harness.subprocesses[0].completion(harness.subprocesses[0], false);
  assert.equal(harness.notifications[0].title, "Não foi possível reiniciar o serviço.");
  findHeaderAction(applet, "Reiniciar serviço de coleta").click();
  assert.equal(harness.subprocesses.length, 2);
  applet.on_applet_removed_from_panel();
});

test("Cinnamon settings opens the same editor as the popup", () => {
  const harness = makeHarness(makeSnapshot());
  const applet = createApplet(harness);
  const setting = cinnamonSettingsSchema["open-editor"];
  assert.ok(cinnamonSettingsSchema.layout.configuration.keys.includes("open-editor"));
  assert.equal(setting.type, "button");
  assert.equal(setting.description, "Abrir editor de contas");
  applet[setting.callback]();
  assert.deepEqual(harness.launchedCommands, [["python3", "/tmp/test-applet/configure.py"]]);
});
