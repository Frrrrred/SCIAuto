"""Lazy desktop methods. Only explicitly declared routes are exposed over HTTP."""
from functools import partial
from importlib import import_module as _mod


def _lib_call(mod_name: str, fn_name: str):
    def _method(self, *args, **kwargs):
        return getattr(_mod(mod_name), fn_name)(self, *args, **kwargs)

    _method.__name__ = fn_name
    return _method


def _proj_call(mod_name: str, fn_name: str, *, use_member_key: bool = False):
    def _method(self, key, *args):
        fn = getattr(_mod(mod_name), fn_name)
        with self.selected(key) as (project, lease, _):
            return fn(project, lease, self.member_key, *args) if use_member_key else fn(project, lease, *args)

    _method.__name__ = fn_name
    return _method


def _desk_call(mod_name: str, cls_name: str, method_name: str, *, pass_key: bool = True):
    def _method(self, key, chat, *args):
        cls = getattr(_mod(mod_name), cls_name)
        with self.selected(key) as scope:
            desk = cls(scope, self.member_key, chat) if pass_key else cls(scope, chat)
            return getattr(desk, method_name)(*args)

    _method.__name__ = method_name
    return _method


def _fig_call(mod_name: str, cls_name: str, method_name: str):
    def _method(self, key, chat, image, *args):
        cls = getattr(_mod(mod_name), cls_name)
        with self.selected(key) as scope:
            return getattr(cls(scope, chat, image), method_name)(*args)

    _method.__name__ = method_name
    return _method


def _rpc(handler, *fields, route=None):
    handler.desktop_route = (route, fields)
    return handler


def _chat_rpc(handler, *fields, route=None):
    return _rpc(handler, "project", "chat", *fields, route=route)


_round = partial(_desk_call, "local_edit_rounds", "Rounds")
_editor = partial(_desk_call, "local_file_changes", "Editor")
_snapshot = partial(_desk_call, "local_git_snapshots", "Snapshots")
_public = partial(_desk_call, "local_public_desk", "PublicDesk")
_desk = partial(_desk_call, "local_research", "Desk")
_goal = partial(_lib_call, "local_goals")
_host = partial(_lib_call, "local_host_desktop")
_studio = partial(_lib_call, "frontend.rpc.library_routes_rpc")


class DesktopApi:
    """Library methods grouped by the service that performs the operation."""
    clean_list = _chat_rpc(_desk_call("local_data_clean", "Cleaning", "catalog", pass_key=False))
    clean_view = _chat_rpc(_desk_call("local_data_clean", "Cleaning", "view", pass_key=False), "source", "version", "page")
    clean_apply = _chat_rpc(_desk_call("local_data_clean", "Cleaning", "apply", pass_key=False), "source", "base", "intent", "rule")
    clean_replay = _chat_rpc(_desk_call("local_data_clean", "Cleaning", "replay", pass_key=False), "source", "version")

    round_list = _chat_rpc(_round("listing"))
    round_start = _chat_rpc(_round("start"), "round")
    round_end = _chat_rpc(_round("end"), "round")
    round_events = _chat_rpc(_round("events"), "round")
    round_read = _chat_rpc(_round("read"), "round", "event")

    edit_source = _chat_rpc(_editor("source"), "item")
    edit_compare = _chat_rpc(_editor("compare"), "path", "origin", "content")
    edit_stage = _chat_rpc(_editor("stage"), "item", "base", "content", "intent")
    edit_save = _chat_rpc(_editor("save"), "item", "base", "content", "intent")
    edit_apply = _chat_rpc(_editor("apply"), "event")
    edit_version = _chat_rpc(_editor("version"), "event", "side")

    git_capture = _chat_rpc(_snapshot("save_snapshot"))
    git_snapshots = _chat_rpc(_snapshot("listing"))
    git_compare = _chat_rpc(_snapshot("compare"), "right", "left", "path")
    git_commit_version = _chat_rpc(_snapshot("commit_version"), "revision", "path")

    proposal_view = _chat_rpc(_desk_call("local_proposal", "Proposal", "view_proposal"), "kind", "rev", "file")
    proposal_bind = _chat_rpc(_desk_call("local_proposal", "Proposal", "bind"), "kind", "base", "file", "index", "spec", "note")
    proposal_open = _chat_rpc(_desk_call("local_proposal", "Proposal", "open_origin"), "kind", "rev", "file", "index", "ref")

    public_supplement = _public("supplement")
    public_search = _chat_rpc(_public("search"), "question", "terms", "scope", "intent")
    paper_state = _chat_rpc(_public("paper_state"))
    paper_import = _chat_rpc(_public("paper_import"), "text", "intent")
    markup_state = _chat_rpc(_public("markup_state"), "key", "sha")
    markup_open = _chat_rpc(_public("markup_open"), "key", "sha", "rev")
    markup_save = _chat_rpc(_public("markup_save"), "key", "sha", "base", "mark")
    paper_open = _chat_rpc(_public("paper_open"), "key")
    public_retry = _chat_rpc(_public("retry"), "key", "service", "attempt")
    public_results = _chat_rpc(_public("state"), "key")
    public_refresh = _chat_rpc(_public("refresh"), "key", "doi", "reason")
    public_screen = _chat_rpc(_public("screen"), "key", "doi", "include", "reason")
    public_passages = _chat_rpc(_public("passages"), "key", "doi", "query")
    public_cite = _chat_rpc(_public("cite"), "key", "doi", "n", "token", "claim", "note")
    public_reopen = _chat_rpc(_public("reopen"), "identity")
    attachment_discover = _chat_rpc(_public("attachment_discover"), "key", "doi")
    attachment_state = _chat_rpc(_public("attachment_state"), "key", "doi")
    attachment_save = _chat_rpc(_public("attachment_save"), "key", "doi", "url")
    review_state = _chat_rpc(_public("review_state"), "rev")
    review_draft = _chat_rpc(_public("review_draft"), "base", "text")
    review_page = _chat_rpc(_public("review_page"), "key", "page")
    review_bind = _chat_rpc(_public("review_bind"), "base", "index", "key", "page", "anchor", "decision", "reason")
    review_open = _chat_rpc(_public("review_open"), "rev", "index", "anchor")
    reading_history = _chat_rpc(_public("reading_history"))
    reading_memo = _chat_rpc(_public("reading_memo"), "identifier", "value", "intent")
    reading_lookup = _chat_rpc(_public("reading_lookup"), "value")
    reading_note = _chat_rpc(_public("reading_note"), "value", "origin", "identity")
    reading_file = _chat_rpc(_public("reading_file"), "value", "origin", "url", "sha", "edition")
    reading_mark = _chat_rpc(_public("reading_mark"), "value", "origin", "sha", "rev")
    attachment_open = _chat_rpc(_public("attachment_open"), "key", "doi", "url", "sha", "edition")

    python_catalog = _chat_rpc(_desk_call("local_python_analysis", "Analysis", "catalog", pass_key=False))
    r_catalog = _chat_rpc(_desk_call("local_python_analysis", "RAnalysis", "catalog", pass_key=False))
    python_record = _chat_rpc(_desk_call("local_python_analysis", "Analysis", "open", pass_key=False), "intent")
    r_record = _chat_rpc(_desk_call("local_python_analysis", "RAnalysis", "open", pass_key=False), "intent")
    python_run = _chat_rpc(_desk_call("local_python_analysis", "Analysis", "run", pass_key=False), "source", "version", "code", "intent")
    r_run = _chat_rpc(_desk_call("local_python_analysis", "RAnalysis", "run", pass_key=False), "source", "version", "code", "intent")

    index_paper = _chat_rpc(_desk("index"), "item")
    paper_search = _chat_rpc(_desk("search"), "query")
    paper_citation = _chat_rpc(_desk("citation"), "sha", "page", "start", "quote", "kind")
    source_pdf = _chat_rpc(_desk("source_pdf"), "sha")
    research_desk = _chat_rpc(_desk("state"), "kind")
    bib_keys = _chat_rpc(_desk("bibliography_keys"), "files")
    bib_save = _chat_rpc(_desk("save_bibliography"), "base", "source")
    resume_draft = _chat_rpc(_desk("resume"), "kind", "rev")
    save_auto_draft = _chat_rpc(_desk("save_for_compile"), "kind", "base", "content")
    save_draft = _chat_rpc(_desk("save"), "kind", "base", "content")
    draft_diff = _chat_rpc(_desk("diff"), "kind", "old", "new")
    clean_draft = _chat_rpc(_desk("clean"), "kind", "rev")
    preview_manuscript = _chat_rpc(_desk("preview_manuscript"), "kind", "content")
    compile_draft = _chat_rpc(_desk("compile"), "kind", "rev")
    saved_build = _chat_rpc(_desk("view"), "kind", "rev")
    manuscript_sync = _chat_rpc(_desk("sync"), "rev", "point")
    import_draft = _chat_rpc(_desk("import_source"), "item", "kind")
    batch_audio = _chat_rpc(_desk("audio"), "items")
    resource_audio = _chat_rpc(_desk("resource_audio"), "resource", "items")
    diarize_audio = _chat_rpc(_desk("diarize_audio"), "resource", "items")
    research_dataset = _chat_rpc(_desk("dataset"))

    science_attachment = _chat_rpc(_fig_call("local_figure_archive", "FigureArchive", "attachment"), "image", "version")
    science_version = _chat_rpc(_fig_call("local_figure_archive", "FigureArchive", "record"), "image", "version")
    science_replay = _chat_rpc(_fig_call("local_figure_archive", "FigureArchive", "replay"), "image", "version")
    figure_package = _chat_rpc(_fig_call("local_figure_archive", "FigureArchive", "export"), "image", "version")
    panel_version = _chat_rpc(_fig_call("local_panel_figures", "Panel", "read"), "image", "version")
    panel_replay = _chat_rpc(_fig_call("local_panel_figures", "Panel", "replay"), "image", "version")

    cancel_copy = _rpc(_lib_call("local_copy", "cancel_copy"), "project", "intent")
    reserve_copy = _rpc(_lib_call("local_copy", "reserve_copy"), "project")
    copy_member = _rpc(_lib_call("local_copy", "copy_member"), "project", "folder", "item", "intent")
    delegate = _chat_rpc(_lib_call("local_delegation", "create"), "intent", "profile", "version", "objective")
    delete_member = _rpc(_lib_call("local_delete", "delete_member"), "project", "item")

    goal_node_action = _chat_rpc(_goal("node_action"), "goal", "node", "action")
    start_goal = _chat_rpc(_goal("start"), "version", "model", "intent", "prompt", "files", "reviewer")
    team_feedback = _chat_rpc(_lib_call("local_team_performance", "feedback"), "goal", "role", "feedback", "revision")
    goal_report = _chat_rpc(_goal("open_report"), "goal")
    resume_goal = _chat_rpc(_goal("resume"), "goal")
    stop_goal = _chat_rpc(_goal("stop"), "goal")

    gui_desktop = _rpc(_lib_call("local_gui", "desktop"), "alias", "version", "project", "op", "args")

    export_host = _rpc(_host("export_host"))
    copy_host = _rpc(_host("copy_host"), "source", "stamp", "version")
    host_sources = _rpc(_host("host_sources"))
    import_host = _rpc(_host("import_host"), "version", "fields")
    preferences = _rpc(_host("preferences"))
    set_preference = _rpc(_host("set_preference"), "name", "value", "version")
    import_preferences = _rpc(_host("import_preferences"), "transfer", "version")

    inspect_host_skill = _rpc(_lib_call("local_host_skills", "inspect_skill"), "project", "archive", route="host-skill-inspect")
    install_host_skill = _rpc(
        _lib_call("local_host_skills", "install"),
        "project", "archive", "ticket", route="host-skill-install",
    )
    remove_host_skill = _rpc(
        _lib_call("local_host_skills", "uninstall"),
        "project", "slug", "revision", route="host-skill-remove",
    )
    open_host_project = _rpc(_lib_call("local_host_worker", "open_project"), "project", route="host-open")
    open_project_folder = _rpc(_lib_call("local_host_worker", "open_project_folder"), "project")
    image_provider = _rpc(_lib_call("local_images", "configure_provider"), "op", "fields")

    checked_skill = _studio("checked_skill")
    generate_image_edit = _studio("generate_image_edit")
    stream_events = _studio("stream_events")
    appearance = _rpc(_studio("appearance"))
    set_appearance = _rpc(_studio("set_appearance"), "theme", "version")
    start_join = _chat_rpc(_studio("start_join"), "intent", "targets")
    add_supplement = _chat_rpc(_studio("add_supplement"), "job", "intent", "text")
    withdraw_supplement = _chat_rpc(_studio("withdraw_supplement"), "job", "intent")
    advance_join = _chat_rpc(_studio("advance_join"), "intent", "offset", "cancel")
    worker_member = _rpc(_studio("worker_member"), "project", "item")
    ssh_hosts = _rpc(_studio("ssh_hosts"))
    ssh_install_client = _rpc(_lib_call("frontend.windows_ssh_client", "install"))
    put_ssh = _rpc(_studio("put_ssh"), "version", "fields")
    ssh_identity = _rpc(_studio("ssh_identity"), "alias", "version", "password")
    ssh_confirm_host = _rpc(_studio("ssh_confirm_host"), "alias", "version", "fingerprint")
    drop_ssh = _rpc(_studio("drop_ssh"), "alias", "version")
    ssh_export = _rpc(_studio("ssh_export"), "alias", "version")
    connectors = _rpc(_studio("connectors"), "project")
    preview_connector = _rpc(_studio("preview_connector"), "project", "entry")
    probe_connector = _rpc(_studio("probe_connector"), "project", "name", "version")
    connector_column = _rpc(_studio("connector_column"), "project", "name", "version", "item", "column")
    cleanup_connectors = _rpc(_studio("cleanup_connectors"), "project")
    put_connector = _rpc(_studio("put_connector"), "project", "version", "entry")
    drop_connector = _rpc(_studio("drop_connector"), "project", "version", "name")
    subagents = _rpc(_studio("subagents"), "project")
    save_subagent = _rpc(_studio("save_subagent"), "project", "filename", "version", "fields")
    delete_subagent = _rpc(_studio("delete_subagent"), "project", "filename", "version")
    memories = _rpc(_studio("memories"), "project")
    memory_policy = _rpc(_studio("memory_policy_view"), "project")
    set_memory_policy = _rpc(_studio("set_memory_policy"), "project", "filename", "version", "revision", "enabled")
    search_memories = _rpc(_studio("search_memories"), "project", "query", "category")
    save_memory = _rpc(_studio("save_memory"), "project", "filename", "version", "fields")
    drop_memory = _rpc(_studio("drop_memory"), "project", "filename", "version")
    chat_instructions = _chat_rpc(_studio("chat_instructions"))
    save_chat_instructions = _chat_rpc(_studio("save_chat_instructions"), "version", "content")
    project_instructions = _rpc(_studio("project_instructions"), "project")
    save_project_instructions = _rpc(_studio("save_project_instructions"), "project", "version", "content")
    save_agent_file = _rpc(_studio("save_agent_file"), "version", "content")
    draft_skills = _rpc(_studio("draft_skills"), "project")
    lab_catalog = _rpc(_studio("lab_catalog"), "project")
    github_list = _rpc(_studio("github_list"), "project", "url", route="github-skills")
    github_preview = _rpc(_studio("github_preview"), "project", "url", "directory", route="github-skill-preview")
    github_install = _rpc(_studio("github_install"), "project", "url", "directory", "ticket", route="github-skill-install")
    inspect_skill = _rpc(_studio("inspect_skill"), "project", "archive", route="skill-inspect")
    install_skill = _rpc(_studio("install_skill"), "project", "archive", "ticket", route="skill-install")
    lab_detail = _rpc(_studio("lab_detail"), "project", "slug", "stamp")
    lab_file = _rpc(_studio("lab_file"), "project", "slug", "stamp", "item")
    new_vector = _rpc(_studio("new_vector"), "project", "intent", "prompt")
    image_gallery = _rpc(_studio("image_gallery"), "project")
    generate_image = _rpc(_studio("generate_image"), "project", "intent", "prompt")
    generate_image_batch = _rpc(
        _studio("generate_image_batch"),
        "project", "intent", "prompt", "count", "references", "aspectRatio",
    )
    image_references = _rpc(_studio("image_references"), "project", "intent")
    image_reference_data = _rpc(_studio("image_reference_data"), "project", "intent", "position")
    image_data = _rpc(_studio("image_data"), "project", "intent")
    image_attempts = _rpc(_studio("image_attempts"), "project", "intent")
    retry_image = _rpc(_studio("retry_image"), "project", "intent", "attempt")
    cancel_image_attempt = _rpc(_studio("cancel_image_attempt"), "project", "intent", "attempt")
    cancel_image = _rpc(_studio("cancel_image"), "project", "intent")
    research_notebook = _chat_rpc(_studio("research_notebook"), "job", "name")

    move_member = _rpc(_lib_call("local_move", "move_member"), "project", "folder", "item")
    follow_move = _rpc(_lib_call("local_move", "follow_move"), "project", "item", "path")
    agent_notebook = _lib_call("local_notebook", "agent_cell")
    notebook = _rpc(_lib_call("local_notebook", "operate"), "project", "op", "args")
    migration_targets = _rpc(_lib_call("local_project_migration", "migration_targets"))
    migrate_project = _rpc(
        _lib_call("local_project_migration", "migrate_project"),
        "project", "target", "stamp", "name", "history", "intent",
    )
    ssh_project = _rpc(
        _lib_call("local_remote_project", "remote_action"),
        "alias", "version", "project", "op", "password", "target",
    )
    rename_member = _rpc(_lib_call("local_rename", "rename_member"), "project", "folder", "item", "name")
    replay_task = _chat_rpc(_lib_call("local_replay", "route"), "op", "args")
    move_sidebar = _rpc(_lib_call("local_sidebar", "move"), "kind", "item", "before", "project", "beforeProject")
    set_archived = _chat_rpc(_lib_call("local_sidebar", "archive"), "archived", route="archive")
    ssh_terminal = _rpc(_lib_call("local_ssh_terminal", "remote_terminal"), "alias", "version", "project", "op", "args")
    tool_policy = _chat_rpc(_lib_call("local_tool_permissions", "set_policy"), "tool", "mode", "revision")
    answer_tool = _chat_rpc(_lib_call("local_tool_permissions", "answer"), "requestId", "decision", "revision")
    auto_relay_clean_chat = _lib_call("local_turns", "auto_relay_clean_chat")
    set_options = _chat_rpc(_lib_call("local_turns", "options"), "version", "model", "options", route="options")
    turn_status = _chat_rpc(_proj_call("local_turns", "turn_status"), "intent")
    ack_turn = _chat_rpc(_proj_call("local_turns", "ack_turn"), "intent")
    release_unconfirmed_turn = _chat_rpc(_lib_call("local_turns", "release_unconfirmed_turn"), "job")
    create_member = _rpc(_lib_call("local_upload", "create_member"), "project", "folder", "name", "kind", "text")
    upload_member = _rpc(_lib_call("local_upload", "upload"), "project", "folder", "name", "encoded")

    git_view = _rpc(_proj_call("local_git_view", "inspect"), "project", "scope", "skip", "anchor")
    host_preview = _rpc(_proj_call("local_host_files", "preview", use_member_key=True), "project", "item")
    members = _rpc(_proj_call("local_members", "listing", use_member_key=True), "project", "path")
    select_member = _rpc(_proj_call("local_members", "select_file", use_member_key=True), "project", "item")
    seen = _chat_rpc(_proj_call("local_navigation", "acknowledge"), "turn")
    edit_task = _chat_rpc(_proj_call("local_navigation", "edit"), "title", "pinned")
    vectors = _rpc(_proj_call("local_vectors", "listing"), "project")
    vector_image = _rpc(_proj_call("local_vectors", "read"), "project", "image", route="vector")
    save_vector = _rpc(_proj_call("local_vectors", "save"), "project", "image", "version", "svg")


def bind_desktop_routes(routes, library):
    # Never derive an attribute name from an incoming request.
    for name, method in vars(DesktopApi).items():
        spec = getattr(method, "desktop_route", None)
        if spec is None:
            continue
        alias, fields = spec
        path = "/local/" + (alias or name.replace("_", "-"))
        if path in routes or len(set(fields)) != len(fields):
            raise ValueError(f"Invalid desktop route {path}")
        routes[path] = (getattr(library, name), fields)
