"""NEWS EDIT PRO Core: exact time, probe, conform, analyze, sync, plan, render, verify, deliver."""
from .timebase import FrameRate, parse_rate
from .config import ProjectConfig
from .probe import probe, MediaInfo, ProbeError
from .fingerprint import fingerprint
from .conform import conform, ConformResult, ConformError
from .proc import ToolError
from .analyze import analyze, AnalyzeOptions, AnalyzeError
from .plan import EDL, Segment, PlanError, parse_keep_ranges, merge_ranges, invert_ranges, scene_ranges, merge_touching
from .render import render, RenderError, RenderResult
from .verify import verify, VerifyResult, Check
from .deliver import deliver, flush, pending, DeliveryResult, DeliverError, VerificationFailed
from .config import VerifyProfile, DeliveryProfile, XDCAMProfile
from .multicam import MultiCam, MultiCamError, Decision, sync_sources
from .multicam_rules import (ShotRules, RuleResult, audio_follow, pattern, envelopes_from_cache, run_audio_follow,
                             run_pattern)
from .xdcam import to_xdcam, check_spec, XDCAMError, XDCAMResult
from .fcpxml import export_fcpxml, export_multicam, probe_media, FCPXMLError, FCPXMLResult
from .jobs import JobStore, Runner, RunnerConfig, InstanceLock, JobError, setup_logging
from .preflight import preflight
from .auth import Auth, AuthError, SupabaseClient, hash_password, verify_password
from .sync import gcc_phat, sync_wavs, sync_clips, SyncResult, SyncError
from .audioclip import conform_audio, conform_for_audio
from .syncreview import review as sync_review, window_peaks, lag_to_shift_samples

__all__ = ["FrameRate", "parse_rate", "ProjectConfig", "probe", "MediaInfo",
           "ProbeError", "fingerprint", "conform", "ConformResult",
           "ConformError", "ToolError", "analyze", "AnalyzeOptions",
           "AnalyzeError", "gcc_phat", "sync_wavs", "sync_clips", "SyncResult", "SyncError", "EDL", "Segment", "PlanError",
           "parse_keep_ranges", "merge_ranges", "invert_ranges", "scene_ranges", "merge_touching",
           "render", "RenderError", "RenderResult", "verify", "VerifyResult", "Check", "deliver", "flush",
           "pending", "DeliveryResult", "DeliverError", "VerificationFailed", "VerifyProfile", "DeliveryProfile",
           "conform_audio", "conform_for_audio", "sync_review", "window_peaks", "lag_to_shift_samples",
           "JobStore", "Runner", "RunnerConfig", "InstanceLock", "JobError", "setup_logging", "preflight",
           "MultiCam", "MultiCamError", "Decision", "sync_sources",
           "ShotRules", "RuleResult", "audio_follow", "pattern", "envelopes_from_cache", "run_audio_follow", "run_pattern",
           "XDCAMProfile", "to_xdcam", "check_spec", "XDCAMError", "XDCAMResult",
           "export_fcpxml", "export_multicam", "probe_media", "FCPXMLError", "FCPXMLResult"]

__version__ = "7.6.0"
