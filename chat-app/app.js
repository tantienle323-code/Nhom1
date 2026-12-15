const API_BASE = window.CHAT_API_URL || location.origin;
const WS_BASE = window.CHAT_WS_URL || `${API_BASE.startsWith("https:") ? "wss" : "ws"}://${new URL(API_BASE).host}/ws`;
const API_URL = `${API_BASE}/api`;
const TOKEN_KEY = "chat_access_token";
const REFRESH_TOKEN_KEY = "chat_refresh_token";
const REMEMBER_KEY = "karatchat_remember_login";
const LAST_USERNAME_KEY = "karatchat_last_username";

// "Ghi nhớ đăng nhập": bật -> localStorage (giữ qua lần mở sau),
// tắt -> sessionStorage (đóng tab là hết phiên). Đọc cả hai nơi.
function readStoredToken(key) {
    try {
        return localStorage.getItem(key) || sessionStorage.getItem(key) || "";
    } catch { return ""; }
}
function tokenStorage() {
    try {
        if (sessionStorage.getItem(REFRESH_TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY)) {
            return sessionStorage;
        }
    } catch { /* bỏ qua */ }
    return localStorage;
}
function persistTokens(remember) {
    const target = remember ? localStorage : sessionStorage;
    const other = remember ? sessionStorage : localStorage;
    try {
        if (accessToken) target.setItem(TOKEN_KEY, accessToken);
        if (refreshToken) target.setItem(REFRESH_TOKEN_KEY, refreshToken);
        other.removeItem(TOKEN_KEY);
        other.removeItem(REFRESH_TOKEN_KEY);
        localStorage.setItem(REMEMBER_KEY, remember ? "1" : "0");
    } catch { /* bỏ qua */ }
}
function clearStoredTokens() {
    for (const store of [localStorage, sessionStorage]) {
        try {
            store.removeItem(TOKEN_KEY);
            store.removeItem(REFRESH_TOKEN_KEY);
        } catch { /* bỏ qua */ }
    }
}
const THEME_KEY = "chat_theme";
const DEFAULT_AVATAR = "https://via.placeholder.com/44";

function showToast(message, type = "info") {
    const toast = document.getElementById("app-toast");
    if (!toast) {
        window.alert(message);
        return;
    }

    toast.textContent = window.KaratI18n ? window.KaratI18n.t(String(message)) : String(message);
    toast.className = `app-toast ${type} show`;
    window.clearTimeout(toast.hideTimer);
    toast.hideTimer = window.setTimeout(() => {
        toast.classList.remove("show");
    }, 2600);
}

if (typeof window !== "undefined" && !window.__chatToastAlertPatched) {
    window.__chatToastAlertPatched = true;
    window.alert = (message) => {
        showToast(message, "error");
        return undefined;
    };
}

let socket = null;
let inboxSocket = null;
let inboxReconnectTimer = null;
let currentUsername = "";
let myAvatarUrl = "";
let currentTargetUser = "";
let currentRoom = "";
let accessToken = readStoredToken(TOKEN_KEY);
let isRegisterMode = false;
let users = [];
let groups = [];
const GOLD_ROOM_ID = "gold-signals";
const GOLD_BOT_USERNAME = "goldbot";
let pinnedRooms = [];
let unreadCounts = {};
let chatStateTimer = null;
let sharedPetRefreshTimer = null;
let reconnectTimer = null;
let reconnectAttempts = 0;
let reconnectingRoom = "";
let heartbeatTimer = null;
let refreshToken = readStoredToken(REFRESH_TOKEN_KEY);
let refreshPromise = null;
const typingUsers = new Map();
let typingStopTimer = null;
let lastTypingSentAt = 0;
let oldestLoadedMessageId = "";
let hasMoreHistory = false;
let pendingReply = null;
let selectedMemoryMessageId = null;
let perspectiveTopics = [];
let selectedPerspectiveTopicId = "";
let perspectiveRefreshTimer = null;
const onlineUsers = new Set();
let activeCall = null;
let pendingCallInvite = null;
let callInviteTimer = null;
let callRingTimer = null;
// STUN giúp hai máy tìm đường trực tiếp; TURN dự phòng (OpenRelay công khai,
// giới hạn băng thông/thông lượng và có thể chậm) cứu các mạng NAT chặt
// (4G, Wi-Fi công ty/trường) nơi đường trực tiếp không qua được.
const CALL_ICE_SERVERS = [
    { urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302", "stun:stun.cloudflare.com:3478"] },
    {
        urls: [
            "turn:openrelay.metered.ca:80",
            "turn:openrelay.metered.ca:443",
            "turns:openrelay.metered.ca:443?transport=tcp",
        ],
        username: "openrelayproject",
        credential: "openrelayproject",
    },
];
const CALL_RING_TIMEOUT_MS = 45000;

function clearCallTimers() {
    if (callInviteTimer) clearTimeout(callInviteTimer);
    if (callRingTimer) clearTimeout(callRingTimer);
    callInviteTimer = null;
    callRingTimer = null;
}

const loginScreen = document.getElementById("login-screen");
const chatScreen = document.getElementById("chat-screen");
const authForm = document.getElementById("auth-form");
const usernameInput = document.getElementById("username-input");
const passwordInput = document.getElementById("password-input");
const phoneInput = document.getElementById("phone-input");
const authPhoneField = document.querySelector(".auth-phone-field");
const confirmPasswordInput = document.getElementById("confirm-password-input");
const tabLoginBtn = document.getElementById("tab-login-btn");
const tabRegisterBtn = document.getElementById("tab-register-btn");
const authSubmitBtn = document.getElementById("auth-submit-btn");
const authSubmitLabel = document.getElementById("auth-submit-label");
const authSubmitSpinner = document.querySelector(".auth-submit-spinner");
const authMessage = document.getElementById("auth-message");
const authRememberInput = document.getElementById("auth-remember-input");
const authCard = document.querySelector(".tg-auth-card");
const authPanelTitle = document.getElementById("auth-panel-title");
const authPanelDescription = document.getElementById("auth-panel-description");
const logoutBtn = document.getElementById("logout-btn");
const appRailAvatar = document.getElementById("app-rail-avatar");
const appRailAvatarButton = document.getElementById("app-rail-avatar-button");
const headerName = document.getElementById("header-name");
const headerAvatar = document.getElementById("header-avatar");
const headerStatus = document.getElementById("header-status");
const videoCallButton = document.getElementById("video-call-btn");
const conversationInfoButton = document.getElementById("conversation-info-btn");
const conversationInfoModal = document.getElementById("conversation-info-modal");
const conversationInfoTitle = document.getElementById("conversation-info-title");
const conversationInfoName = document.getElementById("conversation-info-name");
const conversationInfoAvatar = document.getElementById("conversation-info-avatar");
const conversationInfoStatus = document.getElementById("conversation-info-status");
const conversationInfoCloseButton = document.getElementById("conversation-info-close-btn");
const sharedImagesList = document.getElementById("shared-images-list");
const sharedLinksList = document.getElementById("shared-links-list");
const sharedMembersList = document.getElementById("shared-members-list");
const sharedMembersTab = document.getElementById("shared-members-tab");
const callOverlay = document.getElementById("call-overlay");
const callTitle = document.getElementById("call-title");
const callStatus = document.getElementById("call-status");
const callCloseButton = document.getElementById("call-close-btn");
const callIncoming = document.getElementById("call-incoming");
const callIncomingText = document.getElementById("call-incoming-text");
const callAcceptButton = document.getElementById("call-accept-btn");
const callRejectButton = document.getElementById("call-reject-btn");
const callVideoGrid = document.getElementById("call-video-grid");
const callControls = document.getElementById("call-controls");
const callMicButton = document.getElementById("call-mic-btn");
const callCameraButton = document.getElementById("call-camera-btn");
const callScreenButton = document.getElementById("call-screen-btn");
const callHangupButton = document.getElementById("call-hangup-btn");
const messagesContainer = document.getElementById("messages-container");
if (messagesContainer) {
    messagesContainer.addEventListener("click", (event) => {
        if (event.target instanceof Element && event.target.closest(".msg-more-button, .msg-actions")) return;
        messagesContainer.querySelectorAll(".msg-actions:not(.hidden)").forEach((menu) => {
            menu.classList.add("hidden");
            menu.parentElement?.querySelector(".msg-more-button")?.setAttribute("aria-expanded", "false");
        });
    });
}
const messageInput = document.getElementById("message-input");
const sendBtn = document.getElementById("send-btn");
const emojiPickerButton = document.getElementById("emoji-picker-btn");
const emojiPicker = document.getElementById("emoji-picker");
const openCameraButton = document.getElementById("open-camera-btn");
const cameraModal = document.getElementById("camera-modal");
const cameraPreview = document.getElementById("camera-preview");
const recordedVideoPreview = document.getElementById("recorded-video-preview");
const cameraCanvas = document.getElementById("camera-canvas");
const closeCameraButton = document.getElementById("close-camera-btn");
const capturePhotoButton = document.getElementById("capture-photo-btn");
const retakePhotoButton = document.getElementById("retake-photo-btn");
const sendPhotoButton = document.getElementById("send-photo-btn");
const startVideoRecordingButton = document.getElementById("start-video-recording-btn");
const stopVideoRecordingButton = document.getElementById("stop-video-recording-btn");
const sendRecordedVideoButton = document.getElementById("send-recorded-video-btn");
const cameraRecordingStatus = document.getElementById("camera-recording-status");
const usersList = document.getElementById("users-list");
const groupsList = document.getElementById("groups-list");
const groupModal = document.getElementById("group-modal");
const groupNameInput = document.getElementById("group-name-input");
const groupMembersSelect = document.getElementById("group-members-select");
const createGroupButton = document.getElementById("open-create-group-btn");
const submitGroupButton = document.getElementById("submit-group-btn");
const cancelGroupButton = document.getElementById("cancel-group-btn");
const userSearch = document.querySelector(".tg-search-wrapper input");
const pinnedChatSection = document.getElementById("pinned-chat-section");
const pinnedChatsList = document.getElementById("pinned-chats-list");
const messageSearchOpenButton = document.getElementById("message-search-open-btn");
const messageSearchModal = document.getElementById("message-search-modal");
const messageSearchForm = document.getElementById("message-search-form");
const messageSearchQuery = document.getElementById("message-search-query");
const messageSearchSender = document.getElementById("message-search-sender");
const messageSearchFrom = document.getElementById("message-search-from");
const messageSearchTo = document.getElementById("message-search-to");
const messageSearchStatus = document.getElementById("message-search-status");
const messageSearchResults = document.getElementById("message-search-results");
const replyComposerPreview = document.getElementById("reply-composer-preview");
const replyComposerSender = document.getElementById("reply-composer-sender");
const replyComposerText = document.getElementById("reply-composer-text");
const replyComposerCancel = document.getElementById("reply-composer-cancel");
const pollOpenButton = document.getElementById("poll-open-btn");
const pollModal = document.getElementById("poll-modal");
const pollForm = document.getElementById("poll-form");
const pollQuestionInput = document.getElementById("poll-question-input");
const pollOptionsInputs = document.getElementById("poll-options-inputs");
const pollAddOptionButton = document.getElementById("poll-add-option-btn");
const pollCancelButton = document.getElementById("poll-cancel-btn");
const forwardModal = document.getElementById("forward-modal");
const forwardTargets = document.getElementById("forward-targets");
const forwardCancelButton = document.getElementById("forward-cancel-btn");
const mentionPicker = document.getElementById("mention-picker");
let forwardingMessage = null;
const adminLink = document.getElementById("admin-link");
const chatLayout = document.getElementById("chat-screen");
const profileModal = document.getElementById("profile-modal");
const profileUsername = document.getElementById("profile-username");
const profileAvatarInput = document.getElementById("profile-avatar-input");
const profileAvatarFile = document.getElementById("profile-avatar-file");
const profileAvatarPreview = document.getElementById("profile-avatar-preview");
const profileAvatarFileName = document.getElementById("profile-avatar-file-name");
const profileBioInput = document.getElementById("profile-bio-input");
const profilePhoneInput = document.getElementById("profile-phone-input");
const contactsModal = document.getElementById("contacts-modal");
const friendSearchForm = document.getElementById("friend-search-form");
const friendPhoneSearch = document.getElementById("friend-phone-search");
const friendSearchStatus = document.getElementById("friend-search-status");
const friendSearchResult = document.getElementById("friend-search-result");
const friendRequestsList = document.getElementById("friend-requests-list");
const friendsList = document.getElementById("friends-list");
const contactsDirectoryTab = document.getElementById("contacts-directory-tab");
const contactsSearchTab = document.getElementById("contacts-search-tab");
const friendsDirectoryView = document.getElementById("friends-directory-view");
const friendsSearchView = document.getElementById("friends-search-view");
const worldOpenButton = document.getElementById("world-open-btn");
const worldModal = document.getElementById("world-modal");
const perspectiveOpenButton = document.getElementById("perspective-open-btn");
const perspectiveModal = document.getElementById("perspective-modal");
const perspectiveTopicList = document.getElementById("perspective-topic-list");
const perspectiveTopicDetail = document.getElementById("perspective-topic-detail");
const perspectiveCreateForm = document.getElementById("perspective-create-form");
const perspectiveFeedback = document.getElementById("perspective-feedback");
const perspectiveTopicTitle = document.getElementById("perspective-topic-title");
const perspectiveTopicSituation = document.getElementById("perspective-topic-situation");
const perspectiveTopicThought = document.getElementById("perspective-topic-thought");
const worldMemoryForm = document.getElementById("world-memory-form");
const worldMemoryTitle = document.getElementById("world-memory-title");
const worldMemoryNote = document.getElementById("world-memory-note");
const worldMemories = document.getElementById("world-memories");
const worldFeedback = document.getElementById("world-feedback");
const worldSourcePreview = document.getElementById("world-source-preview");
const worldSourceText = document.getElementById("world-source-text");
const sharedPetCard = document.getElementById("shared-pet-card");
const sharedPetCreateForm = document.getElementById("shared-pet-create-form");
const sharedPetName = document.getElementById("shared-pet-name");
const sharedPetSpecies = document.getElementById("shared-pet-species");
const musicModal = document.getElementById("music-modal");
const musicPlaylistElement = document.getElementById("music-playlist");
const musicLinkForm = document.getElementById("music-link-form");
const musicLibrarySelect = document.getElementById("music-playlist-select");
const musicCreatePlaylistForm = document.getElementById("music-create-playlist-form");
const musicNewPlaylistName = document.getElementById("music-new-playlist-name");
const musicProgressRange = document.getElementById("music-progress-range");
const musicCurrentTime = document.getElementById("music-time-current");
const musicDuration = document.getElementById("music-time-duration");
const musicToggleButton = document.getElementById("music-toggle-btn");
const musicShuffleButton = document.getElementById("music-shuffle-btn");
const musicRepeatButton = document.getElementById("music-repeat-btn");
const musicMiniPlayer = document.getElementById("music-mini-player");
const musicMiniScreen = document.getElementById("music-mini-screen");
const musicMiniTitle = document.getElementById("music-mini-title");
const musicMiniStatus = document.getElementById("music-mini-status");
const musicMiniProgress = document.getElementById("music-mini-progress");
const musicMiniToggleButton = document.getElementById("music-mini-toggle-btn");
const musicMiniPreviousButton = document.getElementById("music-mini-previous-btn");
const musicMiniNextButton = document.getElementById("music-mini-next-btn");
const musicMiniExpandButton = document.getElementById("music-mini-expand-btn");
const musicMiniCloseButton = document.getElementById("music-mini-close-btn");
const musicMinimizeButton = document.getElementById("music-minimize-btn");
const musicSearchForm = document.getElementById("music-search-form");
const musicSearchInput = document.getElementById("music-search-input");
const musicSearchSubmit = document.getElementById("music-search-submit");
const musicSearchStatus = document.getElementById("music-search-status");
const musicSearchResults = document.getElementById("music-search-results");
const musicLinkInput = document.getElementById("music-link-input");
const musicLinkName = document.getElementById("music-link-name");
const musicTrackName = document.getElementById("music-track-name");
const musicPlaybackStatus = document.getElementById("music-playback-status");
const musicPreviousButton = document.getElementById("music-previous-btn");
const musicStopButton = document.getElementById("music-stop-btn");
const musicNextButton = document.getElementById("music-next-btn");
const musicYouTubeFrame = document.getElementById("music-youtube-frame");
const musicEmbedEmpty = document.getElementById("music-embed-empty");
const musicOpenSource = document.getElementById("music-open-source");
const musicFeedback = document.getElementById("music-feedback");
const musicTrackCount = document.getElementById("music-track-count");
const musicShareButton = document.getElementById("music-share-btn");
const musicLeaveShareButton = document.getElementById("music-leave-share-btn");
const musicShareStatus = document.getElementById("music-share-status");
const musicInviteBanner = document.getElementById("music-invite-banner");
const musicInviteDescription = document.getElementById("music-invite-description");
const musicInviteAcceptButton = document.getElementById("music-invite-accept");
const musicInviteDeclineButton = document.getElementById("music-invite-decline");
const sharedTheaterPanel = document.getElementById("shared-theater-panel");
const sharedTheaterScreen = document.getElementById("shared-theater-screen");
const sharedTheaterTitle = document.getElementById("shared-theater-title");
const sharedTheaterParticipants = document.getElementById("shared-theater-participants");
const sharedTheaterPlayPauseButton = document.getElementById("shared-theater-play-pause-btn");
const sharedTheaterStopButton = document.getElementById("shared-theater-stop-btn");
const sharedTheaterCollapseButton = document.getElementById("shared-theater-collapse-btn");
const sharedTheaterLeaveButton = document.getElementById("shared-theater-leave-btn");
const musicEmbedWrap = musicYouTubeFrame?.parentElement;
let musicPlaylist = [];
let musicLibrary = [];
let activeMusicPlaylistId = "default";
let musicFavorites = [];
let musicHistory = [];
let musicLibraryView = "playlist";
let currentMusicIndex = -1;
let currentMusicTrack = null;
let musicShuffle = false;
let musicRepeatMode = "off";
let musicSharedParticipants = new Set();
let draggedMusicIndex = -1;
let musicMiniVisible = false;
let musicSeeking = false;
let youtubePlayer = null;
let youtubePlayerReady = false;
let youtubePlayerPromise = null;
let youtubeApiPromise = null;
let youtubePlayerInstanceGeneration = 0;
let youtubeBufferingTimeoutId = null;
const YOUTUBE_PLAYER_TIMEOUT_MS = 15000;
let musicPlaybackError = "";
let musicSyncActive = false;
let musicSyncRoom = "";
let musicSyncLeader = "";
let pendingMusicInvite = null;
let outgoingMusicInvite = false;
let lastObservedMusicTime = null;
let lastMusicHeartbeatAt = 0;
let pendingMusicPlaybackCommand = null;
let musicLoadGeneration = 0;
let remoteMusicStateGeneration = 0;

function formatApiError(detail) {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
        const messages = detail.map((item) => {
            if (typeof item === "string") return item;
            if (!item || typeof item !== "object") return "";
            const field = Array.isArray(item.loc) ? item.loc.at(-1) : "";
            if (field === "username" && item.type === "string_too_short") {
                return "Tên tài khoản phải có ít nhất 3 ký tự.";
            }
            if (field === "username" && item.type === "string_too_long") {
                return "Tên tài khoản không được dài quá 30 ký tự.";
            }
            if (field === "password" && item.type === "string_too_short") {
                return "Mật khẩu phải có ít nhất 8 ký tự.";
            }
            return String(item.msg || "Dữ liệu nhập chưa hợp lệ.").replace(/^Value error,\s*/, "");
        }).filter(Boolean);
        return [...new Set(messages)].join("\n");
    }
    return "Yêu cầu không thành công.";
}

async function refreshAccessToken() {
    if (!refreshToken) return false;
    if (!refreshPromise) {
        refreshPromise = (async () => {
            try {
                const response = await fetch(`${API_URL}/auth/refresh`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ refresh_token: refreshToken }),
                });
                if (!response.ok) return false;
                const data = await response.json().catch(() => ({}));
                if (!data.access_token) return false;
                accessToken = data.access_token;
                tokenStorage().setItem(TOKEN_KEY, accessToken);
                if (data.refresh_token) {
                    refreshToken = data.refresh_token;
                    tokenStorage().setItem(REFRESH_TOKEN_KEY, refreshToken);
                }
                return true;
            } catch {
                return false;
            } finally {
                refreshPromise = null;
            }
        })();
    }
    return refreshPromise;
}

async function apiFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
    }

    const response = await fetch(`${API_URL}${path}`, { ...options, headers });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401 && accessToken && !options.__retriedAfterRefresh) {
        // Access token hết hạn: thử làm mới bằng refresh token trước khi đăng xuất.
        if (await refreshAccessToken()) {
            return apiFetch(path, { ...options, __retriedAfterRefresh: true });
        }
        signOut(false);
    }
    if (!response.ok) throw new Error(formatApiError(data.detail));
    return data;
}

async function loadProtectedMedia(element, url, fallbackUrl = "") {
    try {
        const response = await fetch(`${API_BASE}${url}`, {
            headers: { Authorization: `Bearer ${accessToken}` },
        });
        if (response.status === 401 && accessToken) signOut(false);
        if (!response.ok) throw new Error(`Tải tệp thất bại (${response.status}).`);
        const objectUrl = URL.createObjectURL(await response.blob());
        const revokeObjectUrl = () => URL.revokeObjectURL(objectUrl);
        element.addEventListener(element instanceof HTMLVideoElement ? "loadedmetadata" : "load", revokeObjectUrl, { once: true });
        element.addEventListener("error", revokeObjectUrl, { once: true });
        if (!element.isConnected) {
            revokeObjectUrl();
            return;
        }
        element.src = objectUrl;
    } catch (error) {
        console.error("Không thể tải tệp trong cuộc trò chuyện:", error);
        if (element instanceof HTMLImageElement) {
            if (fallbackUrl) element.src = fallbackUrl;
            else element.alt = "Không thể tải ảnh đính kèm.";
        }
    }
}

function setAvatarImage(element, value) {
    if (!element) return;
    const source = safeAvatarUrl(value || DEFAULT_AVATAR);
    if (source.startsWith("/uploads/") || source.startsWith("/api/profile/")) {
        loadProtectedMedia(element, source, DEFAULT_AVATAR);
    } else {
        element.src = source;
    }
}

function setAuthenticated(username, token, isAdmin, newRefreshToken = "", remember = null) {
    currentUsername = username;
    accessToken = token;
    if (newRefreshToken) refreshToken = newRefreshToken;
    const keepSession = remember === null
        ? tokenStorage() === localStorage
        : Boolean(remember);
    persistTokens(keepSession);
    try {
        if (keepSession) localStorage.setItem(LAST_USERNAME_KEY, username);
        else localStorage.removeItem(LAST_USERNAME_KEY);
    } catch { /* bỏ qua */ }
    const accountMenuName = document.getElementById("account-menu-name");
    if (accountMenuName) accountMenuName.textContent = username;
    apiFetch(`/profile/${encodeURIComponent(username)}`)
        .then((profile) => {
            myAvatarUrl = profile.avatar_url || "";
            setAvatarImage(appRailAvatar, profile.avatar_url);
            setAvatarImage(document.getElementById("account-menu-avatar"), profile.avatar_url);
            updateFeedComposerAvatar();
        })
        .catch((error) => console.error("Không thể tải ảnh đại diện:", error));
    loadYouTubePlaylist(username);
    if (adminLink) adminLink.classList.toggle("hidden", !isAdmin);
    loginScreen.classList.add("hidden");
    chatScreen.classList.remove("hidden");
    connectInboxSocket();
    loadStories();
    loadUsersList();
    loadGroupsList();
    loadChatState();
    if (chatStateTimer) clearInterval(chatStateTimer);
    chatStateTimer = setInterval(loadChatState, 15000);
    startGoldTicker();
    // Module thông báo/kết bạn nằm cuối file: chờ script chạy xong hẳn.
    setTimeout(() => {
        initPushAfterLogin();
        refreshFriendBadge();
        handlePendingDeepLink();
    }, 0);
}

function connectInboxSocket() {
    if (!currentUsername || !accessToken) return;
    if (inboxSocket && inboxSocket.readyState <= WebSocket.OPEN) return;
    const username = currentUsername;
    const endpoint = `${WS_BASE}/${encodeURIComponent(`inbox_${username}`)}/${encodeURIComponent(username)}`;
    const channel = new WebSocket(endpoint, [`bearer.${accessToken}`, "chat"]);
    inboxSocket = channel;
    const heartbeat = setInterval(() => {
        if (channel.readyState === WebSocket.OPEN) {
            channel.send(JSON.stringify({ type: "ping" }));
        }
    }, 25000);
    channel.onmessage = (event) => {
        let data;
        try {
            data = JSON.parse(event.data);
        } catch {
            return;
        }
        if (data.type === "call_signal") handleCallSignal(data);
        if (data.type === "story_new" || data.type === "story_deleted") scheduleStoryReload();
        if (data.type === "story_reaction") handleStoryReactionRealtime(data);
        if (typeof data.type === "string" && data.type.startsWith("feed_")) handleFeedRealtime(data);
        if (typeof handleSocialRealtime === "function") handleSocialRealtime(data);
    };
    channel.onclose = () => {
        clearInterval(heartbeat);
        if (inboxSocket === channel) inboxSocket = null;
        if (currentUsername === username && accessToken) {
            if (inboxReconnectTimer) clearTimeout(inboxReconnectTimer);
            inboxReconnectTimer = setTimeout(connectInboxSocket, 3000);
        }
    };
}

function showLogin() {
    chatScreen.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    try {
        if (authRememberInput) {
            authRememberInput.checked = localStorage.getItem(REMEMBER_KEY) !== "0";
        }
        const lastUsername = localStorage.getItem(LAST_USERNAME_KEY) || "";
        if (lastUsername && usernameInput && !usernameInput.value) {
            usernameInput.value = lastUsername;
        }
    } catch { /* bỏ qua */ }
    // Tự focus ô đầu tiên còn trống để gõ ngay (không ép trên cảm ứng nhỏ).
    if (window.matchMedia("(min-width: 701px)").matches) {
        setTimeout(() => {
            if (loginScreen.classList.contains("hidden")) return;
            (usernameInput?.value ? passwordInput : usernameInput)?.focus();
        }, 60);
    }
}

function signOut(reload = true) {
    if (typeof unregisterPushOnSignOut === "function") unregisterPushOnSignOut();
    if (inboxReconnectTimer) clearTimeout(inboxReconnectTimer);
    inboxReconnectTimer = null;
    if (inboxSocket) {
        const channel = inboxSocket;
        inboxSocket = null;
        channel.close();
    }
    closeCamera();
    resetStoryState();
    resetFeedState();
    resetProfileState();
    finishVideoCall();
    resetMusicSyncSession(true);
    if (musicYouTubeFrame) {
        musicYouTubeFrame.classList.add("hidden");
    }
    setSharedTheaterVisible(false);
    if (youtubePlayerReady && youtubePlayer) youtubePlayer.stopVideo();
    if (musicEmbedEmpty) musicEmbedEmpty.classList.remove("hidden");
    if (musicOpenSource) musicOpenSource.classList.add("hidden");
    if (musicModal) musicModal.classList.add("hidden");
    stopSharedPetRefresh();
    if (perspectiveModal) perspectiveModal.classList.add("hidden");
    if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
    perspectiveRefreshTimer = null;
    if (chatStateTimer) clearInterval(chatStateTimer);
    chatStateTimer = null;
    stopGoldTicker();
    closeGoldDashboard();
    if (reconnectTimer) clearTimeout(reconnectTimer);
    reconnectTimer = null;
    reconnectingRoom = "";
    perspectiveTopics = [];
    selectedPerspectiveTopicId = "";
    pinnedRooms = [];
    unreadCounts = {};
    musicPlaylist = [];
    musicLibrary = [];
    musicFavorites = [];
    musicHistory = [];
    currentMusicIndex = -1;
    currentMusicTrack = null;
    musicSharedParticipants.clear();
    musicMiniVisible = false;
    musicMiniPlayer?.classList.add("hidden");
    renderMusicPlaylist();
    updateMusicShareControls();
    if (musicTrackName) musicTrackName.textContent = "Chưa chọn bài hát";
    if (musicPlaybackStatus) musicPlaybackStatus.textContent = "Dán link YouTube để bắt đầu.";
    accessToken = "";
    currentUsername = "";
    currentTargetUser = "";
    currentRoom = "";
    groups = [];
    setAvatarImage(appRailAvatar, DEFAULT_AVATAR);
    if (worldOpenButton) worldOpenButton.disabled = true;
    if (perspectiveOpenButton) perspectiveOpenButton.disabled = true;
    if (groupsList) groupsList.replaceChildren();
    refreshToken = "";
    clearStoredTokens();
    stopHeartbeat();
    typingUsers.clear();
    renderTypingIndicator();
    if (socket) {
        const oldSocket = socket;
        socket = null;
        oldSocket.close();
    }
    if (reload) location.reload();
    else showLogin();
}

function setAuthMessage(message = "", type = "error") {
    if (!authMessage) return;
    authMessage.textContent = message;
    authMessage.className = `auth-message is-${type}${message ? "" : " hidden"}`;
}

function markAuthFieldInvalid(input, invalid) {
    if (!input) return;
    input.setAttribute("aria-invalid", invalid ? "true" : "false");
    input.closest(".auth-field")?.classList.toggle("is-invalid", invalid);
}

function setAuthBusy(busy) {
    for (const el of [usernameInput, phoneInput, passwordInput, confirmPasswordInput,
                      authRememberInput, tabLoginBtn, tabRegisterBtn, authSubmitBtn]) {
        if (el) el.disabled = busy;
    }
    document.querySelectorAll("[data-password-toggle]").forEach((btn) => { btn.disabled = busy; });
    authSubmitSpinner?.classList.toggle("hidden", !busy);
    if (authSubmitLabel) {
        authSubmitLabel.textContent = busy
            ? (isRegisterMode ? "Đang tạo tài khoản…" : "Đang đăng nhập…")
            : (isRegisterMode ? "ĐĂNG KÝ" : "ĐĂNG NHẬP");
    }
    authForm?.setAttribute("aria-busy", busy ? "true" : "false");
}

function setAuthMode(register) {
    isRegisterMode = register;
    authCard?.classList.toggle("is-register", register);
    for (const [btn, active] of [[tabLoginBtn, !register], [tabRegisterBtn, register]]) {
        if (!btn) continue;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-selected", String(active));
    }
    document.querySelectorAll(".auth-register-only").forEach((el) => {
        el.classList.toggle("hidden", !register);
    });
    if (phoneInput) phoneInput.required = register;
    if (confirmPasswordInput) confirmPasswordInput.required = register;
    if (passwordInput) passwordInput.autocomplete = register ? "new-password" : "current-password";
    if (authPanelTitle) {
        authPanelTitle.textContent = register ? "Tạo tài khoản" : "Chào mừng trở lại";
    }
    if (authPanelDescription) {
        authPanelDescription.textContent = register
            ? "Tạo tài khoản để bắt đầu kết nối."
            : "Đăng nhập để tiếp tục cuộc trò chuyện.";
    }
    setAuthMessage("");
    for (const input of [usernameInput, phoneInput, passwordInput, confirmPasswordInput]) {
        markAuthFieldInvalid(input, false);
    }
    setAuthBusy(false);
}

tabLoginBtn?.addEventListener("click", () => setAuthMode(false));
tabRegisterBtn?.addEventListener("click", () => setAuthMode(true));

// Hiện/ẩn mật khẩu (nút con mắt trong ô nhập).
document.querySelectorAll("[data-password-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
        const input = document.getElementById(btn.dataset.passwordToggle);
        if (!input) return;
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.setAttribute("aria-pressed", String(show));
        btn.classList.toggle("is-visible", show);
        input.focus();
    });
});

// Gõ lại thì bỏ viền đỏ + thông báo lỗi cũ.
for (const input of [usernameInput, phoneInput, passwordInput, confirmPasswordInput]) {
    input?.addEventListener("input", () => {
        markAuthFieldInvalid(input, false);
        if (authMessage && !authMessage.classList.contains("is-success")) setAuthMessage("");
    });
}

function validateAuthForm() {
    const username = usernameInput.value.trim();
    const password = passwordInput.value;
    const phone = phoneInput?.value.trim() || "";
    const fail = (input, message) => {
        markAuthFieldInvalid(input, true);
        setAuthMessage(message);
        input?.focus();
        return null;
    };
    if (!username) return fail(usernameInput, "Bạn nhập tên tài khoản giúp mình nhé.");
    if (!/^[A-Za-z0-9._-]{3,30}$/.test(username)) {
        return fail(usernameInput, "Tên tài khoản gồm 3–30 ký tự: chữ không dấu, số, dấu chấm, gạch ngang hoặc gạch dưới.");
    }
    if (isRegisterMode && !/^[+0-9][0-9\s.()-]{7,22}$/.test(phone)) {
        return fail(phoneInput, "Số điện thoại chưa đúng định dạng, ví dụ 0912345678.");
    }
    if (!password) return fail(passwordInput, "Bạn nhập mật khẩu giúp mình nhé.");
    if (password.length < 8) return fail(passwordInput, "Mật khẩu phải có ít nhất 8 ký tự.");
    if (isRegisterMode && password !== confirmPasswordInput.value) {
        return fail(confirmPasswordInput, "Mật khẩu xác nhận chưa khớp với mật khẩu ở trên.");
    }
    return { username, password, phone };
}

function friendlyAuthError(error) {
    const raw = String(error?.message || "");
    if (raw.includes("Sai tài khoản hoặc mật khẩu")) {
        return "Tên tài khoản hoặc mật khẩu chưa đúng. Bạn kiểm tra lại nhé.";
    }
    if (raw.includes("đã được đăng ký")) {
        return "Tên tài khoản hoặc số điện thoại đã có người dùng. Bạn thử tên khác nhé.";
    }
    if (raw.includes("quá nhiều lần")) return raw;
    if (error instanceof TypeError || /failed to fetch|network/i.test(raw)) {
        return "Không kết nối được tới máy chủ. Bạn kiểm tra mạng rồi thử lại nhé.";
    }
    return raw || "Có lỗi xảy ra, bạn thử lại sau ít phút nhé.";
}

if (authForm) {
    authForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const data = validateAuthForm();
        if (!data) return;
        const remember = authRememberInput ? authRememberInput.checked : true;
        setAuthMessage("");
        setAuthBusy(true);
        try {
            if (isRegisterMode) {
                await apiFetch("/register", {
                    method: "POST",
                    body: JSON.stringify(data),
                });
                setAuthMode(false);
                if (usernameInput) usernameInput.value = data.username;
                if (passwordInput) passwordInput.value = "";
                if (confirmPasswordInput) confirmPasswordInput.value = "";
                if (phoneInput) phoneInput.value = "";
                setAuthMessage("Đăng ký thành công! Bạn đăng nhập để vào KaratChat nhé.", "success");
                passwordInput?.focus();
                return;
            }
            const result = await apiFetch("/login", {
                method: "POST",
                body: JSON.stringify({ username: data.username, password: data.password }),
            });
            setAuthenticated(result.username, result.access_token, result.is_admin,
                result.refresh_token, remember);
            if (passwordInput) passwordInput.value = "";
        } catch (error) {
            setAuthMessage(friendlyAuthError(error));
            markAuthFieldInvalid(passwordInput, true);
            passwordInput?.select();
        } finally {
            setAuthBusy(false);
        }
    });
}

function getPrivateRoomId(usernameA, usernameB) {
    const [first, second] = [usernameA, usernameB].sort();
    return `chat_${first}_${second}`;
}

function safeAvatarUrl(value) {
    if (/^\/uploads\/[a-f0-9]{32}\.(?:jpe?g|png|gif|webp)$/i.test(value || "")) {
        return value;
    }
    if (/^\/api\/profile\/[A-Za-z0-9_.-]{3,30}\/(?:avatar|cover)(?:\?v=\d+)?$/.test(value || "")) {
        return value;
    }
    try {
        const url = new URL(value);
        return ["http:", "https:"].includes(url.protocol) ? url.href : DEFAULT_AVATAR;
    } catch {
        return DEFAULT_AVATAR;
    }
}

function renderUsersList() {
    if (!usersList) return;
    const filter = userSearch ? userSearch.value.trim().toLocaleLowerCase() : "";
    usersList.replaceChildren();
    for (const user of users.filter((item) =>
        item.username !== currentUsername && item.username.toLocaleLowerCase().includes(filter)
    )) {
        const item = document.createElement("li");
        item.className = `tg-chat-item${currentTargetUser === user.username ? " active" : ""}`;
        item.addEventListener("click", () => switchPrivateChat(user.username, user.avatar));

        const avatar = document.createElement("img");
        avatar.title = "Xem trang cá nhân";
        avatar.addEventListener("click", (event) => {
            event.stopPropagation();
            openProfilePage(user.username);
        });
        setAvatarImage(avatar, user.avatar);
        avatar.alt = "";
        avatar.className = "tg-avatar";
        avatar.onerror = () => { avatar.src = DEFAULT_AVATAR; };

        const info = document.createElement("div");
        info.className = "info";
        const name = document.createElement("h4");
        name.textContent = user.username;
        const bio = document.createElement("p");
        bio.textContent = user.bio || "Nhấn để trò chuyện";
        info.append(name, bio);
        item.append(avatar, info);
        appendUnreadBadge(item, getPrivateRoomId(currentUsername, user.username));
        item.append(createPinButton(getPrivateRoomId(currentUsername, user.username)));
        usersList.append(item);
    }
    renderPinnedChats();
}

function createGoldRoomItem() {
    const item = document.createElement("li");
    item.className = `tg-chat-item gold-room-item${currentRoom === GOLD_ROOM_ID ? " active" : ""}`;
    item.addEventListener("click", () => switchGoldRoom());
    const avatar = document.createElement("span");
    avatar.className = "tg-group-avatar gold-room-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "📈";
    const info = document.createElement("div");
    info.className = "info";
    const name = document.createElement("h4");
    name.textContent = "Tín hiệu giá vàng";
    const detail = document.createElement("p");
    detail.textContent = "Bot Giá Vàng · cập nhật tự động";
    info.append(name, detail);
    item.append(avatar, info);
    appendUnreadBadge(item, GOLD_ROOM_ID);
    item.append(createPinButton(GOLD_ROOM_ID));
    return item;
}

function renderGroupsList() {
    if (!groupsList) return;
    groupsList.replaceChildren();
    const filter = userSearch ? userSearch.value.trim().toLocaleLowerCase() : "";
    const visibleGroups = groups.filter((group) => group.name.toLocaleLowerCase().includes(filter));
    // Phòng tín hiệu giá vàng là phòng công khai, luôn hiện cho mọi tài khoản.
    const showGoldRoom = "tín hiệu giá vàng".includes(filter);
    if (showGoldRoom) groupsList.append(createGoldRoomItem());
    if (!visibleGroups.length) {
        if (!showGoldRoom) {
            const empty = document.createElement("li");
            empty.className = "tg-empty-notice";
            empty.textContent = "Chưa tham gia nhóm nào";
            groupsList.append(empty);
        }
        renderPinnedChats();
        return;
    }
    for (const group of visibleGroups) {
        const item = document.createElement("li");
        item.className = `tg-chat-item${currentRoom === group.id ? " active" : ""}`;
        item.addEventListener("click", () => switchGroupChat(group));
        const avatar = document.createElement("span");
        avatar.className = "tg-group-avatar";
        avatar.setAttribute("aria-hidden", "true");
        avatar.textContent = "👥";
        const info = document.createElement("div");
        info.className = "info";
        const name = document.createElement("h4");
        name.textContent = group.name;
        const detail = document.createElement("p");
        detail.textContent = `${group.members.length} thành viên`;
        info.append(name, detail);
        item.append(avatar, info);
        appendUnreadBadge(item, group.id);
        item.append(createPinButton(group.id));
        groupsList.append(item);
    }
    renderPinnedChats();
}

function getConversationDetails(room) {
    if (room === GOLD_ROOM_ID) return { room, label: "Tín hiệu giá vàng", gold: true };
    const group = groups.find((item) => item.id === room);
    if (group) return { room, label: group.name, group };
    const user = users.find((item) => getPrivateRoomId(currentUsername, item.username) === room);
    return user ? { room, label: user.username, user } : null;
}

function appendUnreadBadge(item, room) {
    const count = unreadCounts[room] || 0;
    if (!count) return;
    const badge = document.createElement("span");
    badge.className = "chat-unread-badge";
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.setAttribute("aria-label", `${count} tin chưa đọc`);
    item.append(badge);
}

function createPinButton(room) {
    const pinned = pinnedRooms.includes(room);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `chat-pin-button${pinned ? " pinned" : ""}`;
    button.textContent = pinned ? "★" : "☆";
    button.title = pinned ? "Bỏ ghim cuộc trò chuyện" : "Ghim cuộc trò chuyện";
    button.setAttribute("aria-label", button.title);
    button.addEventListener("click", async (event) => {
        event.stopPropagation();
        try {
            await apiFetch("/chat-state/pinned", {
                method: "PUT",
                body: JSON.stringify({ room, pinned: !pinned }),
            });
            await loadChatState();
        } catch (error) {
            alert(error.message || "Không thể cập nhật ghim.");
        }
    });
    return button;
}

function renderPinnedChats() {
    if (!pinnedChatSection || !pinnedChatsList) return;
    const conversations = pinnedRooms.map(getConversationDetails).filter(Boolean);
    pinnedChatsList.replaceChildren();
    pinnedChatSection.classList.toggle("hidden", !conversations.length);
    for (const conversation of conversations) {
        const item = document.createElement("li");
        item.className = `tg-chat-item${currentRoom === conversation.room ? " active" : ""}`;
        item.addEventListener("click", () => {
            if (conversation.gold) switchGoldRoom();
            else if (conversation.group) switchGroupChat(conversation.group);
            else switchPrivateChat(conversation.user.username, conversation.user.avatar);
        });
        const avatar = document.createElement("span");
        avatar.className = conversation.group || conversation.gold ? "tg-group-avatar" : "tg-avatar tg-pinned-avatar";
        avatar.textContent = conversation.gold ? "📈" : conversation.group ? "👥" : "✉";
        const info = document.createElement("div");
        info.className = "info";
        const name = document.createElement("h4");
        name.textContent = conversation.label;
        const detail = document.createElement("p");
        detail.textContent = conversation.gold
            ? "Bot Giá Vàng · cập nhật tự động"
            : conversation.group ? `${conversation.group.members.length} thành viên` : "Trò chuyện riêng";
        info.append(name, detail);
        item.append(avatar, info);
        appendUnreadBadge(item, conversation.room);
        item.append(createPinButton(conversation.room));
        pinnedChatsList.append(item);
    }
}

async function loadChatState() {
    if (!currentUsername || !accessToken) return;
    try {
        const state = await apiFetch("/chat-state");
        pinnedRooms = state.pinned_rooms || [];
        unreadCounts = state.unread_counts || {};
        renderGroupsList();
        renderUsersList();
        document.title = state.total_unread
            ? `(${state.total_unread}) KaratChat`
            : (window.KaratI18n ? window.KaratI18n.t("KaratChat · Cộng đồng giá vàng") : "KaratChat");
    } catch (error) {
        console.error("Không thể tải trạng thái cuộc trò chuyện:", error);
    }
}

function renderGroupMemberOptions() {
    if (!groupMembersSelect) return;
    groupMembersSelect.replaceChildren();
    for (const user of users) {
        const label = document.createElement("label");
        label.className = "group-member-option";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = user.username;
        const username = document.createElement("span");
        username.textContent = user.username;
        label.append(checkbox, username);
        groupMembersSelect.append(label);
    }
}

async function loadUsersList() {
    try {
        const usernames = await apiFetch("/users");
        const profiles = await Promise.all(usernames
            .filter((username) => username !== currentUsername)
            .map(async (username) => {
                const profile = await apiFetch(`/profile/${encodeURIComponent(username)}`);
                return {
                    username,
                    bio: profile.bio || "",
                    avatar: safeAvatarUrl(profile.avatar_url || DEFAULT_AVATAR),
                };
            }));
        users = profiles;
        renderUsersList();
        renderGroupMemberOptions();
    } catch (error) {
        console.error("Không thể tải danh sách người dùng:", error);
        alert(error.message || "Không thể tải danh sách người dùng.");
    }
}

async function loadGroupsList() {
    const username = currentUsername;
    try {
        const loadedGroups = await apiFetch("/groups");
        if (currentUsername !== username) return;
        groups = loadedGroups;
        renderGroupsList();
    } catch (error) {
        console.error("Không thể tải danh sách nhóm:", error);
        alert(error.message || "Không thể tải danh sách nhóm.");
    }
}

async function switchGroupChat(group) {
    if (reconnectTimer) clearTimeout(reconnectTimer);
    reconnectTimer = null;
    reconnectingRoom = "";
    reconnectAttempts = 0;
    clearPendingReply();
    finishVideoCall();
    resetMusicSyncSession(true);
    pendingMusicInvite = null;
    if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
    currentTargetUser = "";
    currentRoom = group.id;
    updateVideoCallButton();
    if (conversationInfoButton) conversationInfoButton.disabled = false;
    if (worldOpenButton) worldOpenButton.disabled = true;
    if (perspectiveOpenButton) perspectiveOpenButton.disabled = false;
    if (perspectiveModal) perspectiveModal.classList.add("hidden");
    if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
    perspectiveRefreshTimer = null;
    perspectiveTopics = [];
    selectedPerspectiveTopicId = "";
    if (worldModal) worldModal.classList.add("hidden");
    stopSharedPetRefresh();
    clearMemorySource();
    if (socket) {
        const oldSocket = socket;
        socket = null;
        oldSocket.close();
    }
    if (headerName) headerName.textContent = group.name;
    setAvatarImage(headerAvatar, DEFAULT_AVATAR);
    if (headerStatus) {
        headerStatus.textContent = `${group.members.length} thành viên`;
        headerStatus.classList.remove("is-online");
    }
    setAvatarImage(conversationInfoAvatar, DEFAULT_AVATAR);
    updateMusicShareControls();
    if (chatLayout) chatLayout.classList.add("mobile-chat-open");
    renderUsersList();
    renderGroupsList();
    void openConversationInfo(false);
    try {
        const room = group.id;
        messagesContainer.replaceChildren();
        const history = await apiFetch(`/groups/${encodeURIComponent(room)}/messages`);
        if (currentRoom !== room) return;
        if (!history.length) {
            showEmptyConversation(
                "Nhóm đang chờ tin nhắn",
                "Gửi lời chào đầu tiên để mọi người cùng tham gia cuộc trò chuyện.",
                "👥",
            );
        } else {
            for (const message of history) renderMessage(message);
        }
        scrollToBottom();
        await markChatRead(room);
        connectWebSocket(room, currentUsername);
    } catch (error) {
        alert(error.message || "Không thể mở nhóm chat.");
    }
}

async function switchGoldRoom() {
    if (typeof hideGoldSignalToast === "function") hideGoldSignalToast();
    if (reconnectTimer) clearTimeout(reconnectTimer);
    reconnectTimer = null;
    reconnectingRoom = "";
    reconnectAttempts = 0;
    clearPendingReply();
    finishVideoCall();
    resetMusicSyncSession(true);
    pendingMusicInvite = null;
    if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
    currentTargetUser = "";
    currentRoom = GOLD_ROOM_ID;
    updateVideoCallButton();
    if (conversationInfoButton) conversationInfoButton.disabled = false;
    if (worldOpenButton) worldOpenButton.disabled = true;
    if (perspectiveOpenButton) perspectiveOpenButton.disabled = true;
    if (perspectiveModal) perspectiveModal.classList.add("hidden");
    if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
    perspectiveRefreshTimer = null;
    perspectiveTopics = [];
    selectedPerspectiveTopicId = "";
    if (worldModal) worldModal.classList.add("hidden");
    stopSharedPetRefresh();
    clearMemorySource();
    if (socket) {
        const oldSocket = socket;
        socket = null;
        oldSocket.close();
    }
    if (headerName) headerName.textContent = "Tín hiệu giá vàng";
    setAvatarImage(headerAvatar, DEFAULT_AVATAR);
    if (headerStatus) {
        headerStatus.textContent = "Bot Giá Vàng · cập nhật tự động";
        headerStatus.classList.remove("is-online");
    }
    setAvatarImage(conversationInfoAvatar, DEFAULT_AVATAR);
    updateMusicShareControls();
    if (chatLayout) chatLayout.classList.add("mobile-chat-open");
    renderUsersList();
    renderGroupsList();
    void openConversationInfo(false);
    try {
        await loadHistory(GOLD_ROOM_ID);
        if (currentRoom !== GOLD_ROOM_ID) return;
        await markChatRead(GOLD_ROOM_ID);
        connectWebSocket(GOLD_ROOM_ID, currentUsername);
    } catch (error) {
        alert(error.message || "Không thể mở phòng tín hiệu giá vàng.");
    }
}

if (createGroupButton) {
    createGroupButton.addEventListener("click", () => {
        if (groupNameInput) groupNameInput.value = "";
        if (groupMembersSelect) {
            groupMembersSelect.querySelectorAll("input[type=checkbox]").forEach((checkbox) => {
                checkbox.checked = false;
            });
        }
        if (groupModal) groupModal.classList.remove("hidden");
    });
}

if (cancelGroupButton) {
    cancelGroupButton.addEventListener("click", () => {
        if (groupModal) groupModal.classList.add("hidden");
    });
}

if (groupModal) {
    groupModal.addEventListener("click", (event) => {
        if (event.target === groupModal) groupModal.classList.add("hidden");
    });
}

if (submitGroupButton) {
    submitGroupButton.addEventListener("click", async () => {
        const name = groupNameInput.value.trim();
        const selectedMembers = [...groupMembersSelect.querySelectorAll("input:checked")]
            .map((checkbox) => checkbox.value);
        if (!name) return alert("Vui lòng nhập tên nhóm.");
        if (!selectedMembers.length) return alert("Hãy chọn ít nhất một thành viên khác.");
        if (selectedMembers.length > 49) return alert("Mỗi nhóm có thể mời tối đa 49 thành viên khác.");
        submitGroupButton.disabled = true;
        try {
            const group = await apiFetch("/groups", {
                method: "POST",
                body: JSON.stringify({ name, members: selectedMembers }),
            });
            if (groupModal) groupModal.classList.add("hidden");
            await loadGroupsList();
            await switchGroupChat({
                ...group,
                members: group.members || [...selectedMembers, currentUsername],
            });
        } catch (error) {
            alert(error.message || "Không thể tạo nhóm.");
        } finally {
            submitGroupButton.disabled = false;
        }
    });
}

function setPresence(username, isOnline) {
    if (isOnline) onlineUsers.add(username);
    else onlineUsers.delete(username);
    if (username === currentTargetUser && headerStatus) {
        headerStatus.textContent = isOnline ? "trực tuyến" : "ngoại tuyến";
        headerStatus.classList.toggle("is-online", isOnline);
    }
}

function updateVideoCallButton() {
    if (videoCallButton) {
        videoCallButton.disabled =
            !currentRoom || socket?.readyState !== WebSocket.OPEN ||
            Boolean(activeCall) || Boolean(pendingCallInvite);
        const quickCallButton = document.getElementById("conversation-quick-call");
        if (quickCallButton) quickCallButton.disabled = videoCallButton.disabled;
    }
}

function sendCallSignal(action, callId, details = {}) {
    const channel = socket?.readyState === WebSocket.OPEN
        ? socket
        : inboxSocket?.readyState === WebSocket.OPEN
            ? inboxSocket
            : null;
    if (!channel || !callId) return false;
    const callRoom = activeCall?.id === callId
        ? activeCall.room
        : pendingCallInvite?.call_id === callId
            ? pendingCallInvite.room
            : currentRoom;
    if (!callRoom) return false;
    channel.send(JSON.stringify({
        type: "call_signal",
        action,
        call_id: callId,
        room: callRoom,
        ...details,
    }));
    return true;
}

function setCallStatus(message) {
    if (callStatus) callStatus.textContent = message;
}

function createCallVideoTile(username, local = false) {
    const tile = document.createElement("div");
    tile.className = `call-video-tile${local ? " local" : ""}`;
    const video = document.createElement("video");
    video.autoplay = true;
    video.playsInline = true;
    video.muted = local;
    video.controls = !local;
    const label = document.createElement("span");
    label.textContent = local ? `${username} (bạn)` : username;
    tile.append(video, label);
    callVideoGrid?.append(tile);
    return { tile, video, label };
}

function setCallLocalStream(stream, isScreenShare = false) {
    if (!activeCall) return;
    let localTile = activeCall.localTile;
    if (!localTile) {
        localTile = createCallVideoTile(currentUsername, true);
        activeCall.localTile = localTile;
    }
    localTile.video.srcObject = stream;
    localTile.tile.classList.toggle("screen-share", isScreenShare);
    localTile.video.play().catch(() => {});
}

function renderCallStatus() {
    if (!activeCall) return;
    const others = [...activeCall.participants].filter((name) => name !== currentUsername);
    if (!others.length) {
        setCallStatus("Đang chờ người khác tham gia...");
        return;
    }
    const connected = others.filter(
        (name) => activeCall.peers.get(name)?.pc.connectionState === "connected",
    );
    setCallStatus(connected.length
        ? `Đang gọi cùng ${connected.join(", ")}`
        : `Đang kết nối với ${others.join(", ")}...`);
}

function closeCallPeer(username) {
    const peer = activeCall?.peers.get(username);
    if (peer) {
        peer.pc.onicecandidate = null;
        peer.pc.ontrack = null;
        peer.pc.onconnectionstatechange = null;
        peer.pc.close();
        peer.tile.remove();
        activeCall.peers.delete(username);
    }
    activeCall.participants.delete(username);
    renderCallStatus();
}

function createCallPeer(username) {
    if (!activeCall) throw new Error("Cuộc gọi đã kết thúc.");
    const existing = activeCall.peers.get(username);
    if (existing) return existing;

    const pc = new RTCPeerConnection({ iceServers: CALL_ICE_SERVERS });
    const videoStream = activeCall.screenStream || activeCall.localStream;
    for (const track of videoStream.getVideoTracks()) pc.addTrack(track, videoStream);
    for (const track of activeCall.localStream.getAudioTracks()) {
        pc.addTrack(track, activeCall.localStream);
    }
    // Thiếu camera/mic vẫn phải nhận được hình/tiếng của phía kia.
    if (!videoStream.getVideoTracks().length) pc.addTransceiver("video", { direction: "recvonly" });
    if (!activeCall.localStream.getAudioTracks().length) pc.addTransceiver("audio", { direction: "recvonly" });

    const remoteStream = new MediaStream();
    const { tile, video } = createCallVideoTile(username);
    video.srcObject = remoteStream;
    const peer = {
        pc, stream: remoteStream, tile, video,
        pendingCandidates: activeCall.earlyCandidates.get(username) || [],
        makingOffer: false,
        ignoreOffer: false,
        iceRestarted: false,
        disconnectTimer: null,
    };
    activeCall.earlyCandidates.delete(username);
    activeCall.peers.set(username, peer);
    pc.onicecandidate = (event) => {
        if (event.candidate) {
            sendCallSignal("ice", activeCall?.id, {
                target: username,
                candidate: event.candidate.toJSON(),
            });
        }
    };
    pc.ontrack = (event) => {
        const incomingStream = event.streams[0];
        if (incomingStream) {
            peer.video.srcObject = incomingStream;
            peer.stream = incomingStream;
        } else if (!peer.stream.getTracks().some((track) => track.id === event.track.id)) {
            peer.stream.addTrack(event.track);
        }
        peer.tile.classList.toggle(
            "audio-only",
            !peer.stream.getVideoTracks().some((track) => track.enabled),
        );
        peer.video.play().catch(() => {
            setCallStatus(`Nhấn Phát trên khung video của ${username} để bật hình/tiếng.`);
        });
    };
    pc.onconnectionstatechange = () => {
        if (!activeCall || !activeCall.peers.has(username)) return;
        if (pc.connectionState === "connected") {
            peer.iceRestarted = false;
            if (peer.disconnectTimer) clearTimeout(peer.disconnectTimer);
            peer.disconnectTimer = null;
            renderCallStatus();
        } else if (pc.connectionState === "disconnected") {
            setCallStatus(`Kết nối với ${username} đang chập chờn, đang thử lại...`);
            if (!peer.disconnectTimer) {
                peer.disconnectTimer = setTimeout(() => {
                    peer.disconnectTimer = null;
                    if (pc.connectionState === "disconnected") void restartCallIce(username);
                }, 5000);
            }
        } else if (pc.connectionState === "failed") {
            if (!peer.iceRestarted) {
                void restartCallIce(username);
            } else {
                setCallStatus(`Không kết nối được hình/tiếng với ${username}. Mạng của một trong hai bên đang chặn cuộc gọi — hãy thử đổi Wi-Fi/4G rồi gọi lại.`);
            }
        }
    };
    return peer;
}

async function flushCallCandidates(peer) {
    for (const candidate of peer.pendingCandidates.splice(0)) {
        await peer.pc.addIceCandidate(candidate);
    }
}

async function createCallOffer(username, iceRestart = false) {
    const peer = createCallPeer(username);
    if (peer.makingOffer || peer.pc.signalingState !== "stable") return;
    peer.makingOffer = true;
    try {
        const offer = await peer.pc.createOffer(iceRestart ? { iceRestart: true } : undefined);
        await peer.pc.setLocalDescription(offer);
        if (!sendCallSignal("offer", activeCall?.id, {
            target: username,
            description: peer.pc.localDescription,
        })) {
            throw new Error("Mất kết nối chat; không gửi được lời mời kết nối video.");
        }
    } finally {
        peer.makingOffer = false;
    }
}

async function restartCallIce(username) {
    const peer = activeCall?.peers.get(username);
    if (!peer || peer.iceRestarted) return;
    peer.iceRestarted = true;
    setCallStatus(`Đang kết nối lại với ${username}...`);
    try {
        await createCallOffer(username, true);
    } catch (error) {
        console.error("Không thể khởi động lại ICE:", error);
    }
}

async function handleCallSignal(data) {
    if (data.sender === currentUsername) return;

    if (data.action === "invite") {
        // Lời mời được phát cả trong phòng lẫn tới mọi phòng người nhận
        // đang mở, nên bản trùng của cùng cuộc gọi phải bỏ qua, không từ chối.
        if (activeCall?.id === data.call_id || pendingCallInvite?.call_id === data.call_id) return;
        if (activeCall || pendingCallInvite) {
            sendCallSignal("reject", data.call_id, { room: data.room || currentRoom });
            return;
        }
        pendingCallInvite = { ...data, room: data.room || currentRoom };
        clearCallTimers();
        // Lời mời gửi lại sau khi mạng chớp chỉ còn một phần thời gian
        // chờ: reo đúng phần còn lại, không reo quá hạn người gọi.
        const ringMs = Number.isFinite(data.expires_in_ms)
            ? Math.min(CALL_RING_TIMEOUT_MS, Math.max(1000, data.expires_in_ms))
            : CALL_RING_TIMEOUT_MS;
        callRingTimer = setTimeout(() => {
            if (pendingCallInvite?.call_id === data.call_id) rejectVideoCall();
        }, ringMs);
        updateVideoCallButton();
        if (callTitle) callTitle.textContent = pendingCallInvite.room.startsWith("group_") ? "Cuộc gọi nhóm" : "Cuộc gọi video";
        if (callIncomingText) callIncomingText.textContent = `${data.sender} đang mời bạn tham gia cuộc gọi video.`;
        callIncoming?.classList.remove("hidden");
        callVideoGrid?.classList.add("hidden");
        callControls?.classList.add("hidden");
        callCloseButton?.classList.add("hidden");
        callOverlay?.classList.remove("hidden");
        setCallStatus("Cuộc gọi đến");
        return;
    }

    if (data.action === "reject") {
        if (activeCall?.id === data.call_id) {
            clearCallTimers();
            const others = [...activeCall.participants].filter((name) => name !== currentUsername);
            setCallStatus(`${data.sender} đã từ chối cuộc gọi.`);
            if (!others.length) callCloseButton?.classList.remove("hidden");
        }
        return;
    }
    if (data.action === "peer_left") {
        if (
            pendingCallInvite?.call_id === data.call_id
            && pendingCallInvite.sender === data.sender
        ) {
            // Người gọi đã hủy/mất kết nối trong lúc đang reo: tắt chuông.
            clearCallTimers();
            pendingCallInvite = null;
            callOverlay?.classList.add("hidden");
            callIncoming?.classList.add("hidden");
            updateVideoCallButton();
            return;
        }
        if (activeCall?.id === data.call_id) {
            closeCallPeer(data.sender);
            const others = [...activeCall.participants].filter((name) => name !== currentUsername);
            if (!others.length) {
                setCallStatus(`${data.sender} đã rời cuộc gọi.`);
                callCloseButton?.classList.remove("hidden");
            }
        }
        return;
    }
    if (data.action === "join") {
        if (!activeCall || activeCall.id !== data.call_id || data.sender === currentUsername) return;
        clearCallTimers();
        activeCall.participants.add(data.sender);
        renderCallStatus();
        try {
            await createCallOffer(data.sender);
        } catch (error) {
            console.error("Không thể kết nối người tham gia cuộc gọi:", error);
            setCallStatus(error.message || `Không thể kết nối với ${data.sender}.`);
        }
        return;
    }
    if (!activeCall || activeCall.id !== data.call_id || data.target !== currentUsername) return;
    activeCall.participants.add(data.sender);
    renderCallStatus();

    try {
        if (data.action === "offer") {
            const peer = createCallPeer(data.sender);
            // Hai bên cùng gửi offer (glare): bên "lịch sự" (tên nhỏ hơn)
            // nhường bằng rollback, bên còn lại bỏ qua offer trùng.
            const polite = currentUsername < data.sender;
            const collision = peer.makingOffer || peer.pc.signalingState !== "stable";
            peer.ignoreOffer = !polite && collision;
            if (peer.ignoreOffer) return;
            if (collision) await peer.pc.setLocalDescription({ type: "rollback" });
            await peer.pc.setRemoteDescription(data.description);
            await flushCallCandidates(peer);
            const answer = await peer.pc.createAnswer();
            await peer.pc.setLocalDescription(answer);
            if (!sendCallSignal("answer", activeCall.id, {
                target: data.sender,
                description: peer.pc.localDescription,
            })) throw new Error("Mất kết nối chat; không gửi được phản hồi cuộc gọi.");
        } else if (data.action === "answer") {
            const peer = activeCall.peers.get(data.sender);
            if (!peer) return;
            await peer.pc.setRemoteDescription(data.description);
            await flushCallCandidates(peer);
        } else if (data.action === "ice") {
            const peer = activeCall.peers.get(data.sender);
            if (!peer) {
                // Candidate tới trước cả offer: giữ lại, đừng đánh rơi.
                const queued = activeCall.earlyCandidates.get(data.sender) || [];
                queued.push(data.candidate);
                activeCall.earlyCandidates.set(data.sender, queued);
                return;
            }
            if (peer.pc.remoteDescription) {
                await peer.pc.addIceCandidate(data.candidate).catch(() => {});
            } else peer.pendingCandidates.push(data.candidate);
        }
    } catch (error) {
        console.error("Không thể xử lý tín hiệu cuộc gọi:", error);
        setCallStatus(`Lỗi kết nối với ${data.sender}. Hãy kiểm tra mạng hoặc bật HTTPS.`);
    }
}

async function acquireCallMedia() {
    if (!window.RTCPeerConnection || !window.MediaStream) {
        throw new Error("Trình duyệt này không hỗ trợ gọi video WebRTC.");
    }
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error("Trình duyệt yêu cầu HTTPS để dùng camera/micro trên thiết bị khác. Hãy mở trang bằng HTTPS.");
    }
    const video = { width: { ideal: 1280 }, height: { ideal: 720 } };
    try {
        return await navigator.mediaDevices.getUserMedia({ audio: true, video });
    } catch (error) {
        // Thiếu camera hoặc mic không được làm hỏng cả cuộc gọi:
        // hạ xuống chỉ tiếng, rồi chỉ hình.
        if (error.name === "NotAllowedError") {
            throw new Error("Bạn chưa cấp quyền camera/micro cho trang này. Hãy bấm biểu tượng khóa trên thanh địa chỉ, cho phép Camera và Micro rồi gọi lại.");
        }
        try {
            return await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
        } catch {
            try {
                return await navigator.mediaDevices.getUserMedia({ audio: false, video });
            } catch {
                throw new Error("Không tìm thấy camera hoặc micro khả dụng trên thiết bị này.");
            }
        }
    }
}

function prepareActiveCall(callId, initiator, localStream) {
    activeCall = {
        id: callId,
        room: currentRoom,
        initiator,
        localStream,
        screenStream: null,
        localTile: null,
        peers: new Map(),
        earlyCandidates: new Map(),
        participants: new Set([currentUsername]),
    };
    callIncoming?.classList.add("hidden");
    callVideoGrid?.classList.remove("hidden");
    callControls?.classList.remove("hidden");
    callCloseButton?.classList.add("hidden");
    callOverlay?.classList.remove("hidden");
    if (callTitle) callTitle.textContent = currentRoom.startsWith("group_") ? "Cuộc gọi nhóm" : "Cuộc gọi video";
    setCallLocalStream(localStream);
    if (callMicButton) {
        const hasMic = localStream.getAudioTracks().length > 0;
        callMicButton.disabled = !hasMic;
        callMicButton.textContent = hasMic ? "🎙️ Tắt mic" : "🔇 Không có mic";
        callMicButton.setAttribute("aria-pressed", String(hasMic));
    }
    if (callCameraButton) {
        const hasCamera = localStream.getVideoTracks().length > 0;
        callCameraButton.disabled = !hasCamera;
        callCameraButton.textContent = hasCamera ? "📷 Tắt camera" : "🚫 Không có camera";
        callCameraButton.setAttribute("aria-pressed", String(hasCamera));
    }
    if (callScreenButton) {
        callScreenButton.textContent = "🖥️ Chia sẻ màn hình";
        callScreenButton.setAttribute("aria-pressed", "false");
    }
    updateVideoCallButton();
    renderCallStatus();
}

async function startVideoCall() {
    if (!currentRoom || socket?.readyState !== WebSocket.OPEN || activeCall) return;
    const callRoom = currentRoom;
    const callSocket = socket;
    let localStream = null;
    try {
        localStream = await acquireCallMedia();
        if (currentRoom !== callRoom || socket !== callSocket || socket?.readyState !== WebSocket.OPEN) {
            localStream.getTracks().forEach((track) => track.stop());
            return;
        }
        const callId = crypto.randomUUID ?
            crypto.randomUUID() :
            ([...crypto.getRandomValues(new Uint8Array(16))]
                .map((value) => value.toString(16).padStart(2, "0"))
                .join(""));
        prepareActiveCall(callId, currentUsername, localStream);
        if (!sendCallSignal("invite", callId, { target: currentTargetUser || undefined })) {
            finishVideoCall(false);
            alert("Không gửi được lời mời. Hãy kết nối lại chat rồi thử lại.");
            return;
        }
        setCallStatus("Đang mời thành viên trong cuộc trò chuyện...");
        clearCallTimers();
        callInviteTimer = setTimeout(() => {
            if (!activeCall || activeCall.id !== callId) return;
            const others = [...activeCall.participants].filter((name) => name !== currentUsername);
            if (!others.length) {
                setCallStatus("Không ai bắt máy. Hãy thử gọi lại sau.");
                callCloseButton?.classList.remove("hidden");
            }
        }, CALL_RING_TIMEOUT_MS);
    } catch (error) {
        if (localStream && activeCall?.localStream !== localStream) {
            localStream.getTracks().forEach((track) => track.stop());
        }
        console.error("Không thể bắt đầu cuộc gọi video:", error);
        alert(error.message || "Không thể truy cập camera hoặc micro. Hãy kiểm tra quyền truy cập của trình duyệt.");
    }
}

async function acceptVideoCall() {
    const invite = pendingCallInvite;
    if (!invite) return;
    clearCallTimers();
    if (invite.room !== currentRoom) {
        // Lời mời tới khi đang mở phòng khác: chuyển đúng cuộc trò chuyện
        // trước (giữ lại lời mời, tránh finishVideoCall gửi reject hộ).
        pendingCallInvite = null;
        try {
            if (invite.room.startsWith("group_")) {
                const group = groups.find((item) => item.id === invite.room);
                if (!group) throw new Error("Không tìm thấy nhóm của cuộc gọi này.");
                await switchGroupChat(group);
            } else {
                await switchPrivateChat(invite.sender);
            }
            const deadline = Date.now() + 10000;
            while (
                (currentRoom !== invite.room || socket?.readyState !== WebSocket.OPEN)
                && Date.now() < deadline
            ) {
                await new Promise((resolve) => setTimeout(resolve, 200));
            }
            if (currentRoom !== invite.room || socket?.readyState !== WebSocket.OPEN) {
                throw new Error("Không kết nối được tới cuộc trò chuyện của cuộc gọi.");
            }
        } catch (error) {
            console.error("Không thể chuyển tới phòng cuộc gọi:", error);
            setCallStatus(error.message || "Không thể tham gia cuộc gọi.");
            callOverlay?.classList.add("hidden");
            updateVideoCallButton();
            return;
        }
        pendingCallInvite = invite;
    }
    if (socket?.readyState !== WebSocket.OPEN) return;
    let localStream = null;
    try {
        localStream = await acquireCallMedia();
        if (pendingCallInvite?.call_id !== invite.call_id || socket?.readyState !== WebSocket.OPEN) {
            localStream.getTracks().forEach((track) => track.stop());
            return;
        }
        pendingCallInvite = null;
        prepareActiveCall(invite.call_id, invite.sender, localStream);
        activeCall.participants.add(invite.sender);
        renderCallStatus();
        if (!sendCallSignal("join", invite.call_id)) finishVideoCall(false);
    } catch (error) {
        if (localStream && activeCall?.localStream !== localStream) {
            localStream.getTracks().forEach((track) => track.stop());
        }
        console.error("Không thể tham gia cuộc gọi video:", error);
        setCallStatus(error.message || "Không thể truy cập camera hoặc micro.");
    }
}

function rejectVideoCall() {
    clearCallTimers();
    if (pendingCallInvite) sendCallSignal("reject", pendingCallInvite.call_id);
    pendingCallInvite = null;
    callOverlay?.classList.add("hidden");
    callIncoming?.classList.add("hidden");
    updateVideoCallButton();
}

function finishVideoCall(notify = true) {
    clearCallTimers();
    const call = activeCall;
    if (notify && call && call.room === currentRoom) sendCallSignal("leave", call.id);
    if (notify && pendingCallInvite?.room === currentRoom) {
        sendCallSignal("reject", pendingCallInvite.call_id);
    }
    activeCall = null;
    if (call) {
        for (const peer of call.peers.values()) {
            if (peer.disconnectTimer) clearTimeout(peer.disconnectTimer);
            peer.pc.close();
        }
        for (const track of call.localStream.getTracks()) track.stop();
        for (const track of call.screenStream?.getTracks() || []) track.stop();
    }
    pendingCallInvite = null;
    callVideoGrid?.replaceChildren();
    callOverlay?.classList.add("hidden");
    callIncoming?.classList.add("hidden");
    callVideoGrid?.classList.remove("hidden");
    callControls?.classList.add("hidden");
    callCloseButton?.classList.add("hidden");
    updateVideoCallButton();
}

async function toggleCallScreenShare() {
    if (!activeCall) return;
    if (activeCall.screenStream) {
        stopCallScreenShare();
        return;
    }
    if (!navigator.mediaDevices?.getDisplayMedia) {
        setCallStatus("Trình duyệt này không hỗ trợ chia sẻ màn hình.");
        return;
    }
    try {
        const stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
        if (!activeCall) {
            stream.getTracks().forEach((track) => track.stop());
            return;
        }
        activeCall.screenStream = stream;
        const screenTrack = stream.getVideoTracks()[0];
        for (const peer of activeCall.peers.values()) {
            const sender = peer.pc.getSenders().find((item) => item.track?.kind === "video");
            if (sender) await sender.replaceTrack(screenTrack);
        }
        setCallLocalStream(stream, true);
        if (callScreenButton) {
            callScreenButton.textContent = "⏹ Dừng chia sẻ";
            callScreenButton.setAttribute("aria-pressed", "true");
        }
        if (callCameraButton) callCameraButton.disabled = true;
        if (callScreenButton) callScreenButton.disabled = false;
        screenTrack.addEventListener("ended", stopCallScreenShare, { once: true });
        setCallStatus("Đang chia sẻ màn hình.");
    } catch (error) {
        if (error.name !== "NotAllowedError") {
            console.error("Không thể chia sẻ màn hình:", error);
            setCallStatus("Không thể chia sẻ màn hình. Hãy thử cấp quyền hoặc dùng trình duyệt khác.");
        }
    }
}

function stopCallScreenShare() {
    if (!activeCall?.screenStream) return;
    const call = activeCall;
    const cameraTrack = call.localStream.getVideoTracks()[0];
    call.screenStream.getTracks().forEach((track) => track.stop());
    call.screenStream = null;
    if (cameraTrack) {
        for (const peer of call.peers.values()) {
            const sender = peer.pc.getSenders().find((item) => item.track?.kind === "video");
            if (sender) sender.replaceTrack(cameraTrack).catch((error) => {
                console.error("Không thể khôi phục camera:", error);
            });
        }
    }
    setCallLocalStream(call.localStream);
    if (callScreenButton) {
        callScreenButton.textContent = "🖥️ Chia sẻ màn hình";
        callScreenButton.setAttribute("aria-pressed", "false");
    }
    if (callCameraButton) {
        callCameraButton.disabled = !call.localStream.getVideoTracks().length;
    }
    renderCallStatus();
}

if (videoCallButton) videoCallButton.addEventListener("click", startVideoCall);
if (callAcceptButton) callAcceptButton.addEventListener("click", acceptVideoCall);
if (callRejectButton) callRejectButton.addEventListener("click", rejectVideoCall);
if (callHangupButton) callHangupButton.addEventListener("click", () => finishVideoCall());
if (callCloseButton) callCloseButton.addEventListener("click", () => finishVideoCall());
if (callMicButton) {
    callMicButton.addEventListener("click", () => {
        const track = activeCall?.localStream.getAudioTracks()[0];
        if (!track) return;
        track.enabled = !track.enabled;
        callMicButton.textContent = track.enabled ? "🎙️ Tắt mic" : "🔇 Bật mic";
        callMicButton.setAttribute("aria-pressed", String(track.enabled));
    });
}
if (callCameraButton) {
    callCameraButton.addEventListener("click", () => {
        const track = activeCall?.localStream.getVideoTracks()[0];
        if (!track) return;
        track.enabled = !track.enabled;
        callCameraButton.textContent = track.enabled ? "📷 Tắt camera" : "🚫 Bật camera";
        callCameraButton.setAttribute("aria-pressed", String(track.enabled));
    });
}
if (callScreenButton) callScreenButton.addEventListener("click", toggleCallScreenShare);

async function switchPrivateChat(targetUser, avatar) {
    if (reconnectTimer) clearTimeout(reconnectTimer);
    reconnectTimer = null;
    reconnectingRoom = "";
    reconnectAttempts = 0;
    clearPendingReply();
    finishVideoCall();
    resetMusicSyncSession(true);
    pendingMusicInvite = null;
    if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
    currentTargetUser = targetUser;
    if (worldOpenButton) worldOpenButton.disabled = false;
    if (perspectiveOpenButton) perspectiveOpenButton.disabled = true;
    if (perspectiveModal) perspectiveModal.classList.add("hidden");
    if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
    perspectiveRefreshTimer = null;
    if (worldModal) worldModal.classList.add("hidden");
    stopSharedPetRefresh();
    clearMemorySource();
    if (socket) {
        const oldSocket = socket;
        socket = null;
        oldSocket.close();
    }
    currentRoom = getPrivateRoomId(currentUsername, targetUser);
    updateVideoCallButton();
    if (conversationInfoButton) conversationInfoButton.disabled = false;
    updateMusicShareControls();
    if (headerName) headerName.textContent = targetUser;
    setAvatarImage(headerAvatar, avatar);
    if (headerStatus) {
        headerStatus.textContent = "đang kết nối...";
        headerStatus.classList.remove("is-online");
    }
    setAvatarImage(conversationInfoAvatar, avatar);
    if (chatLayout) chatLayout.classList.add("mobile-chat-open");
    renderUsersList();
    renderGroupsList();
    void openConversationInfo(false);

    try {
        await loadHistory(currentRoom);
        await markChatRead(currentRoom);
        connectWebSocket(currentRoom, currentUsername);
    } catch (error) {
        alert(error.message || "Không thể mở cuộc trò chuyện.");
    }
}

function updateConversationInfoTab(selectedTab) {
    for (const tab of conversationInfoModal?.querySelectorAll("[data-info-tab]") || []) {
        const selected = tab.dataset.infoTab === selectedTab;
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
        if (tab === document.activeElement && !selected) tab.blur();
    }
    for (const panel of conversationInfoModal?.querySelectorAll(".conversation-info-panel") || []) {
        panel.classList.toggle("hidden", panel.id !== `shared-${selectedTab}-panel`);
    }
}

function setSharedContentStatus(panel, message) {
    const status = panel?.querySelector(".shared-content-status");
    if (status) {
        status.textContent = message;
        status.classList.toggle("hidden", !message);
    }
}

function renderSharedImages(images) {
    sharedImagesList?.replaceChildren();
    const panel = document.getElementById("shared-images-panel");
    setSharedContentStatus(panel, images.length ? "" : "Chưa có hình ảnh nào được chia sẻ.");
    for (const image of images) {
        const item = document.createElement("figure");
        item.className = "shared-image-item";
        const thumbnail = document.createElement("img");
        thumbnail.alt = `Ảnh được chia sẻ bởi ${image.sender || "thành viên"}`;
        thumbnail.loading = "lazy";
        loadProtectedMedia(thumbnail, image.url);
        const caption = document.createElement("figcaption");
        caption.textContent = [image.sender, image.timestamp].filter(Boolean).join(" · ");
        item.append(thumbnail, caption);
        sharedImagesList?.append(item);
    }
}

function renderSharedLinks(links) {
    sharedLinksList?.replaceChildren();
    const panel = document.getElementById("shared-links-panel");
    const safeLinks = [];
    for (const link of links) {
        let parsedUrl;
        try {
            parsedUrl = new URL(link.url);
        } catch {
            continue;
        }
        if (!["http:", "https:"].includes(parsedUrl.protocol)) continue;
        safeLinks.push({ ...link, parsedUrl });
    }
    setSharedContentStatus(panel, safeLinks.length ? "" : "Chưa có liên kết nào được chia sẻ.");
    for (const link of safeLinks) {
        const item = document.createElement("a");
        item.className = "shared-link-item";
        item.href = link.parsedUrl.href;
        item.target = "_blank";
        item.rel = "noopener noreferrer";
        const host = document.createElement("strong");
        host.textContent = link.parsedUrl.hostname;
        const address = document.createElement("span");
        address.textContent = link.url;
        const caption = document.createElement("small");
        caption.textContent = [link.sender, link.timestamp].filter(Boolean).join(" · ");
        item.append(host, address, caption);
        sharedLinksList?.append(item);
    }
    if (sharedLinksList?.childElementCount && panel) setSharedContentStatus(panel, "");
}

function renderSharedMembers(group) {
    sharedMembersList?.replaceChildren();
    for (const username of group?.members || []) {
        const item = document.createElement("div");
        item.className = "shared-member-item";
        const avatar = document.createElement("span");
        avatar.className = "shared-member-avatar";
        avatar.setAttribute("aria-hidden", "true");
        avatar.textContent = Array.from(username)[0]?.toLocaleUpperCase() || "?";
        const name = document.createElement("strong");
        name.textContent = username;
        const role = document.createElement("small");
        role.textContent = username === currentUsername
            ? "Bạn"
            : username === group.created_by
                ? "Trưởng nhóm"
                : "Thành viên";
        item.append(avatar, name, role);
        sharedMembersList?.append(item);
    }
}

async function openConversationInfo(showPanel = true) {
    const room = currentRoom;
    if (!room || !conversationInfoModal) return;
    const group = groups.find((item) => item.id === room);
    const title = headerName?.textContent || "Cuộc trò chuyện";
    if (conversationInfoTitle) conversationInfoTitle.textContent = title;
    if (conversationInfoName) conversationInfoName.textContent = title;
    if (conversationInfoStatus) {
        conversationInfoStatus.textContent = group
            ? `${group.members.length} thành viên${group.created_by ? ` · Tạo bởi ${group.created_by}` : ""}`
            : headerStatus?.textContent || "Trò chuyện riêng";
    }
    sharedMembersTab?.classList.toggle("hidden", !group);
    const quickMembersButton = document.getElementById("conversation-quick-members");
    quickMembersButton?.classList.toggle("hidden", !group);
    const quickWorldButton = document.getElementById("conversation-quick-world");
    const quickPerspectiveButton = document.getElementById("conversation-quick-perspective");
    if (quickWorldButton) quickWorldButton.disabled = Boolean(worldOpenButton?.disabled);
    if (quickPerspectiveButton) quickPerspectiveButton.disabled = Boolean(perspectiveOpenButton?.disabled);
    if (group) renderSharedMembers(group);
    updateConversationInfoTab("images");
    renderSharedImages([]);
    renderSharedLinks([]);
    setSharedContentStatus(document.getElementById("shared-images-panel"), "Đang tải ảnh đã chia sẻ...");
    setSharedContentStatus(document.getElementById("shared-links-panel"), "Đang tải liên kết đã chia sẻ...");
    const isMobile = window.matchMedia("(max-width: 700px)").matches;
    if (isMobile && !showPanel) {
        conversationInfoModal.classList.add("hidden");
    } else {
        conversationInfoModal.classList.remove("hidden");
    }
    conversationInfoModal.classList.toggle("mobile-info-open", isMobile && showPanel);
    conversationInfoModal.classList.toggle("tablet-info-open", !isMobile && window.innerWidth <= 1200 && showPanel);
    try {
        const shared = await apiFetch(`/messages/${encodeURIComponent(room)}/shared`);
        if (currentRoom !== room || conversationInfoModal.classList.contains("hidden")) return;
        renderSharedImages(shared.images || []);
        renderSharedLinks(shared.links || []);
    } catch (error) {
        console.error("Không thể tải ảnh và liên kết đã chia sẻ:", error);
        setSharedContentStatus(document.getElementById("shared-images-panel"), "Không thể tải ảnh đã chia sẻ.");
        setSharedContentStatus(document.getElementById("shared-links-panel"), "Không thể tải liên kết đã chia sẻ.");
    }
}

conversationInfoButton?.addEventListener("click", () => openConversationInfo(true));
conversationInfoCloseButton?.addEventListener("click", () => {
    conversationInfoModal?.classList.remove("mobile-info-open");
    conversationInfoModal?.classList.add("hidden");
});
conversationInfoModal?.addEventListener("click", (event) => {
    if (event.target === conversationInfoModal) {
        conversationInfoModal.classList.remove("mobile-info-open");
        conversationInfoModal.classList.add("hidden");
    }
});
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
        conversationInfoModal?.classList.remove("mobile-info-open");
        conversationInfoModal?.classList.add("hidden");
    }
});
conversationInfoModal?.querySelectorAll("[data-info-tab]").forEach((tab) => {
    tab.addEventListener("click", () => updateConversationInfoTab(tab.dataset.infoTab));
});
document.getElementById("conversation-quick-call")?.addEventListener("click", () => videoCallButton?.click());
document.getElementById("conversation-quick-world")?.addEventListener("click", () => worldOpenButton?.click());
document.getElementById("conversation-quick-perspective")?.addEventListener("click", () => perspectiveOpenButton?.click());
document.getElementById("conversation-quick-pin")?.addEventListener("click", () => {
    document.querySelector(".tg-chat-item.active .chat-pin-button")?.click();
});
document.getElementById("conversation-quick-members")?.addEventListener("click", () => updateConversationInfoTab("members"));
document.getElementById("header-contacts-btn")?.addEventListener("click", () => openContactsModal("search"));
document.getElementById("rail-files-btn")?.addEventListener("click", () => {
    if (!currentRoom) return;
    openConversationInfo().then(() => updateConversationInfoTab("images"));
});
document.getElementById("rail-create-group-btn")?.addEventListener("click", () => openContactsModal("search"));
document.getElementById("rail-settings-btn")?.addEventListener("click", () => myProfileBtn?.click());
const themeToggleBtns = document.querySelectorAll("[data-theme-toggle]");
function syncThemeToggle() {
    const isLight = document.documentElement.dataset.theme === "light";
    themeToggleBtns.forEach((btn) => {
        btn.textContent = isLight ? "🌙" : "☀️";
        btn.setAttribute("aria-pressed", String(isLight));
    });
}
syncThemeToggle();
themeToggleBtns.forEach((btn) => btn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem(THEME_KEY, next); } catch { /* bỏ qua nếu storage bị chặn */ }
    syncThemeToggle();
}));

const HISTORY_PAGE_SIZE = 50;
const loadOlderBtn = document.getElementById("load-older-btn");

function updateLoadOlderButton() {
    if (loadOlderBtn) loadOlderBtn.classList.toggle("hidden", !hasMoreHistory);
}

async function loadHistory(room) {
    if (!messagesContainer) return;
    messagesContainer.replaceChildren();
    oldestLoadedMessageId = "";
    hasMoreHistory = false;
    updateLoadOlderButton();
    updatePinnedBar(null);
    const history = await apiFetch(`/messages/${encodeURIComponent(room)}?limit=${HISTORY_PAGE_SIZE}`);
    if (currentRoom !== room) return;
    if (!history.length) {
        showEmptyConversation(
            room === GOLD_ROOM_ID ? "Chưa có tín hiệu nào" : "Bắt đầu cuộc trò chuyện",
            room === GOLD_ROOM_ID
                ? "Bot Giá Vàng sẽ tự đăng giá, dự báo và cảnh báo vào phòng này."
                : "Gửi lời chào đầu tiên để mở đầu câu chuyện của hai bạn.",
            room === GOLD_ROOM_ID ? "📈" : "✉",
        );
    } else {
        for (const message of history) renderMessage(message);
        oldestLoadedMessageId = history[0]._id || "";
        hasMoreHistory = history.length >= HISTORY_PAGE_SIZE;
    }
    updateLoadOlderButton();
    refreshPinnedBar(room);
    scrollToBottom();
}

async function loadOlderMessages() {
    if (!currentRoom || !oldestLoadedMessageId || !hasMoreHistory || !messagesContainer) return;
    const room = currentRoom;
    const before = oldestLoadedMessageId;
    const previousHeight = messagesContainer.scrollHeight;
    const older = await apiFetch(
        `/messages/${encodeURIComponent(room)}?limit=${HISTORY_PAGE_SIZE}&before=${encodeURIComponent(before)}`,
    );
    if (room !== currentRoom || !older.length) {
        hasMoreHistory = false;
        updateLoadOlderButton();
        return;
    }
    // Render tạm vào fragment rồi chèn lên đầu để giữ thứ tự thời gian.
    const anchor = messagesContainer.firstChild;
    const rendered = [];
    for (const message of older) {
        const beforeCount = messagesContainer.childElementCount;
        renderMessage(message);
        const node = messagesContainer.lastElementChild;
        if (node && messagesContainer.childElementCount > beforeCount) rendered.push(node);
    }
    for (let i = rendered.length - 1; i >= 0; i -= 1) {
        messagesContainer.insertBefore(rendered[i], anchor);
    }
    oldestLoadedMessageId = older[0]._id || before;
    hasMoreHistory = older.length >= HISTORY_PAGE_SIZE;
    updateLoadOlderButton();
    messagesContainer.scrollTop += messagesContainer.scrollHeight - previousHeight;
}

if (loadOlderBtn) loadOlderBtn.addEventListener("click", () => {
    loadOlderMessages().catch((error) => console.error("Không thể tải tin cũ hơn:", error));
});

async function markChatRead(room) {
    if (!room || room !== currentRoom || document.visibilityState !== "visible") return;
    try {
        await apiFetch(`/chat-state/read/${encodeURIComponent(room)}`, { method: "POST" });
        unreadCounts[room] = 0;
        renderGroupsList();
        renderUsersList();
        document.title = Object.values(unreadCounts).reduce((total, count) => total + count, 0)
            ? `(${Object.values(unreadCounts).reduce((total, count) => total + count, 0)}) KaratChat`
            : (window.KaratI18n ? window.KaratI18n.t("KaratChat · Cộng đồng giá vàng") : "KaratChat");
    } catch (error) {
        console.error("Không thể cập nhật tin đã đọc:", error);
    }
}

function startHeartbeat(activeSocket) {
    stopHeartbeat();
    heartbeatTimer = setInterval(() => {
        if (socket === activeSocket && activeSocket.readyState === WebSocket.OPEN) {
            try { activeSocket.send(JSON.stringify({ type: "ping" })); } catch { /* onclose sẽ xử lý */ }
        }
    }, 25000);
}

function stopHeartbeat() {
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    heartbeatTimer = null;
}

const typingIndicator = document.getElementById("typing-indicator");

function renderTypingIndicator() {
    if (!typingIndicator) return;
    const names = [...typingUsers.keys()];
    if (!names.length) {
        typingIndicator.classList.add("hidden");
        typingIndicator.textContent = "";
        return;
    }
    typingIndicator.textContent = names.length === 1
        ? `${names[0]} đang nhập…`
        : `${names.slice(0, 2).join(", ")}${names.length > 2 ? ` và ${names.length - 2} người khác` : ""} đang nhập…`;
    typingIndicator.classList.remove("hidden");
}

function noteTyping(username, isTyping) {
    if (!username || username === currentUsername) return;
    if (isTyping) {
        typingUsers.set(username, Date.now() + 4000);
    } else {
        typingUsers.delete(username);
    }
    renderTypingIndicator();
}

setInterval(() => {
    const now = Date.now();
    let changed = false;
    for (const [name, expires] of typingUsers) {
        if (expires <= now) { typingUsers.delete(name); changed = true; }
    }
    if (changed) renderTypingIndicator();
}, 1000);

function sendTyping(isTyping) {
    if (!socket || socket.readyState !== WebSocket.OPEN || !currentRoom) return;
    const now = Date.now();
    if (isTyping && now - lastTypingSentAt < 2500) return;
    lastTypingSentAt = now;
    try { socket.send(JSON.stringify({ type: "typing", is_typing: isTyping })); } catch { /* bỏ qua */ }
}

function noteComposerTyping() {
    sendTyping(true);
    if (typingStopTimer) clearTimeout(typingStopTimer);
    typingStopTimer = setTimeout(() => sendTyping(false), 3000);
}

function stopComposerTyping() {
    if (typingStopTimer) clearTimeout(typingStopTimer);
    typingStopTimer = null;
    lastTypingSentAt = 0;
    sendTyping(false);
}

const pinnedBar = document.getElementById("pinned-messages-bar");
const pinnedPreview = document.getElementById("pinned-messages-preview");
let latestPinnedMessage = null;

if (pinnedBar) {
    const goToPinned = () => {
        if (!latestPinnedMessage?._id) return;
        const target = document.getElementById(`msg-${latestPinnedMessage._id}`);
        if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "center" });
            target.classList.add("message-reply-target");
            setTimeout(() => target.classList.remove("message-reply-target"), 1400);
        }
    };
    pinnedBar.addEventListener("click", goToPinned);
    pinnedBar.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); goToPinned(); }
    });
}


function updatePinnedBar(message) {
    if (!pinnedBar || !pinnedPreview) return;
    if (!message) {
        latestPinnedMessage = null;
        pinnedBar.classList.add("hidden");
        return;
    }
    latestPinnedMessage = message;
    pinnedPreview.textContent = `${message.sender || ""}: ${String(message.content || "").slice(0, 90)}`;
    pinnedBar.classList.remove("hidden");
}

async function refreshPinnedBar(room) {
    try {
        const pinned = await apiFetch(`/messages/${encodeURIComponent(room)}/pinned`);
        if (room !== currentRoom) return;
        updatePinnedBar(pinned.length ? pinned[pinned.length - 1] : null);
    } catch (error) {
        console.error("Không thể tải tin đã ghim:", error);
    }
}

function applyPinUpdate(messageId, isPinned) {
    const item = document.getElementById(`msg-${messageId}`);
    if (item) {
        item.classList.toggle("is-pinned", Boolean(isPinned));
        item.querySelector(".message-pin-badge")?.remove();
        if (isPinned) {
            const badge = document.createElement("div");
            badge.className = "message-pin-badge";
            badge.textContent = "📌 Đã ghim";
            item.prepend(badge);
        }
        const pinBtn = item.querySelector(".msg-pin-action");
        if (pinBtn) pinBtn.textContent = isPinned ? "Bỏ ghim" : "📌 Ghim";
    }
    if (currentRoom) refreshPinnedBar(currentRoom);
}

function connectWebSocket(room, username) {
    const endpoint = `${WS_BASE}/${encodeURIComponent(room)}/${encodeURIComponent(username)}`;
    const activeSocket = new WebSocket(endpoint, [`bearer.${accessToken}`, "chat"]);
    socket = activeSocket;
    reconnectingRoom = room;
    activeSocket.onopen = () => {
        reconnectAttempts = 0;
        if (reconnectTimer) clearTimeout(reconnectTimer);
        reconnectTimer = null;
        startHeartbeat(activeSocket);
        if (socket === activeSocket && headerStatus) {
            headerStatus.textContent = "đã kết nối";
            headerStatus.classList.remove("is-online");
        }
        if (room === currentRoom) {
            loadHistory(room).then(() => markChatRead(room)).catch((error) => {
                console.error("Không thể đồng bộ tin nhắn sau khi kết nối lại:", error);
            });
        }
        updateMusicShareControls();
        updateVideoCallButton();
    };
    activeSocket.onmessage = (event) => {
        let data;
        try {
            data = JSON.parse(event.data);
        } catch {
            console.error("Backend gửi dữ liệu WebSocket không hợp lệ.");
            return;
        }

        if (data.type === "pong") {
            // Heartbeat OK, không cần hiển thị gì.
        } else if (data.type === "typing") {
            noteTyping(data.username, data.is_typing);
        } else if (data.type === "pin_update") {
            applyPinUpdate(data._id, data.is_pinned);
        } else if (data.type === "presence") {
            setPresence(data.username, data.online);
        } else if (data.type === "shared_pet_update") {
            if (data.room === currentRoom && worldModal && !worldModal.classList.contains("hidden")) {
                renderSharedPet(data.pet);
                if (worldFeedback) {
                    worldFeedback.textContent = data.message || "";
                    worldFeedback.classList.remove("error");
                }
            }
        } else if (data.type === "edit_message") {
            const message = document.getElementById(`msg-${data._id}`);
            const body = message?.querySelector(".content > span");
            if (body) {
                body.replaceChildren();
                appendTextWithMentions(body, data.new_content);
                body.append(" (đã sửa)");
            }
        } else if (data.type === "gold_signal_alert") {
            // Bot vừa đăng tín hiệu vào gold-signals: đang xem phòng đó thì
            // tin tự hiện qua broadcast phòng, không cần toast làm phiền.
            if (currentRoom !== GOLD_ROOM_ID) {
                unreadCounts[GOLD_ROOM_ID] = (unreadCounts[GOLD_ROOM_ID] || 0) + 1;
                renderGroupsList();
                showGoldSignalToast(data.title);
            }
        } else if (data.type === "poll_update") {
            const message = document.getElementById(`msg-${data._id}`);
            const card = message?.querySelector(".poll-card");
            if (card && data.poll) renderPollCard(card, data._id, data.poll);
        } else if (data.type === "reaction_update") {
            const message = document.getElementById(`msg-${data._id}`);
            const reactions = message?.querySelector(".message-reactions");
            if (reactions) renderMessageReactions(reactions, data.reactions);
        } else if (data.type === "delivery_receipt") {
            const message = document.getElementById(`msg-${data.message_id}`);
            const status = message?.querySelector(".message-delivery-status");
            if (status) {
                status.dataset.delivered = JSON.stringify(data.delivered_to || []);
                status.textContent = currentRoom.startsWith("group_")
                    ? `Đã nhận (${(data.delivered_to || []).length})`
                    : "Đã nhận";
            }
        } else if (data.type === "read_receipt") {
            if (data.reader !== currentUsername) {
                messagesContainer?.querySelectorAll(".msg.sent .message-delivery-status").forEach((status) => {
                    const readers = new Set(JSON.parse(status.dataset.readers || "[]"));
                    readers.add(data.reader);
                    status.dataset.readers = JSON.stringify([...readers]);
                    status.textContent = currentRoom.startsWith("group_")
                        ? `Đã xem (${readers.size})`
                        : "Đã xem";
                    status.classList.add("is-read");
                });
            }
        } else if (data.type === "delete_message") {
            const message = document.getElementById(`msg-${data._id}`);
            if (message) {
                message.querySelector(".content").textContent = "Tin nhắn đã được thu hồi";
                message.querySelector(".content").classList.add("deleted");
                message.classList.remove("is-pinned");
                message.querySelector(".message-pin-badge")?.remove();
                message.querySelector(".msg-actions")?.remove();
                message.querySelector(".message-reactions")?.remove();
                message.querySelector(".msg-reaction-picker")?.remove();
                if (latestPinnedMessage?._id === data._id && currentRoom) refreshPinnedBar(currentRoom);
            }
        } else if (data.type === "call_signal") {
            handleCallSignal(data);
        } else if (data.type === "music_sync") {
            handleMusicSyncEvent(data);
        } else if (data.type === "error") {
            if (
                outgoingMusicInvite &&
                data.message?.startsWith("Cần có ít nhất một thành viên đang mở cuộc trò chuyện này")
            ) {
                outgoingMusicInvite = false;
                musicSyncActive = false;
                musicSyncRoom = "";
                musicSyncLeader = "";
                musicSharedParticipants.clear();
                if (musicShareStatus) musicShareStatus.textContent = data.message;
                setSharedTheaterVisible(false);
                updateMusicShareControls();
            }
            if (activeCall) {
                setCallStatus(data.message);
                if (data.message.includes("đã đủ") || data.message.includes("không còn hoạt động")) {
                    finishVideoCall(false);
                }
            }
            alert(data.message);
        } else {
            renderMessage(data);
            if (data.type === "chat" && data.sender !== currentUsername && activeSocket.readyState === WebSocket.OPEN) {
                activeSocket.send(JSON.stringify({
                    type: "message_delivered",
                    message_id: data._id,
                }));
            }
            scrollToBottom();
            if (data.sender !== currentUsername && document.visibilityState === "visible") {
                markChatRead(room);
            } else if (
                data.sender !== currentUsername &&
                document.visibilityState === "hidden" &&
                "Notification" in window &&
                Notification.permission === "granted" &&
                typeof data.content === "string" &&
                data.content.toLocaleLowerCase().includes(`@${currentUsername}`.toLocaleLowerCase())
            ) {
                new Notification(`Được nhắc đến trong ${headerName?.textContent || "cuộc trò chuyện"}`, {
                    body: data.content.slice(0, 160),
                });
            }
            if (worldModal && !worldModal.classList.contains("hidden")) refreshWorld();
        }
    };
    activeSocket.onclose = (event) => {
        if (socket !== activeSocket) return;
        socket = null;
        stopHeartbeat();
        typingUsers.clear();
        renderTypingIndicator();
        setPresence(currentTargetUser, false);
        if (musicSyncRoom === room) resetMusicSyncSession(false);
        if (activeCall?.room === room || pendingCallInvite?.room === room) finishVideoCall(false);
        updateMusicShareControls();
        updateVideoCallButton();
        if (event.code === 4401) {
            alert("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
            signOut(false);
        } else if (event.code === 4403) {
            reconnectingRoom = "";
            if (headerStatus) headerStatus.textContent = "không có quyền truy cập";
        } else if (currentRoom === room && reconnectingRoom === room && !reconnectTimer) {
            const delay = Math.min(30000, 1000 * (2 ** Math.min(reconnectAttempts, 5)));
            reconnectAttempts += 1;
            if (headerStatus) headerStatus.textContent = "mất kết nối · đang thử lại";
            reconnectTimer = setTimeout(() => {
                reconnectTimer = null;
                if (!socket && currentRoom === room && accessToken) connectWebSocket(room, username);
            }, delay);
        }
    };
    activeSocket.onerror = () => {
        if (socket === activeSocket && headerStatus) headerStatus.textContent = "mất kết nối";
    };
}

function renderMessage(message) {
    if (!messagesContainer) return;
    if (message._id && document.getElementById(`msg-${message._id}`)) return;
    messagesContainer.querySelector(".tg-empty-notice, .chat-welcome, .chat-thread-empty")?.remove();
    const item = document.createElement("div");
    const isSent = message.sender === currentUsername;
    const isBotMessage = Boolean(message.is_bot) || message.sender === GOLD_BOT_USERNAME;
    item.className = `msg ${isSent ? "sent" : "received"}`;
    if (isBotMessage) item.classList.add("bot-message");
    if (message._id) item.id = `msg-${message._id}`;
    if (message.is_pinned) {
        item.classList.add("is-pinned");
        const pinBadge = document.createElement("div");
        pinBadge.className = "message-pin-badge";
        pinBadge.textContent = "📌 Đã ghim";
        item.append(pinBadge);
    }

    if ((currentRoom.startsWith("group_") || currentRoom === GOLD_ROOM_ID) && !isSent) {
        const sender = document.createElement("div");
        sender.className = "tg-group-sender";
        sender.textContent = isBotMessage ? "Bot Giá Vàng" : (message.sender || "Thành viên");
        if (isBotMessage) {
            const badge = document.createElement("span");
            badge.className = "bot-badge";
            badge.textContent = "BOT";
            sender.append(" ", badge);
        }
        item.append(sender);
    }

    const content = document.createElement("div");
    content.className = "content";

    const textVal = message.content || "";
    if (message.reply_to) {
        const quote = document.createElement("button");
        quote.type = "button";
        quote.className = "message-reply-quote";
        const quoteSender = document.createElement("strong");
        quoteSender.textContent = message.reply_to.sender || "Tin nhắn";
        const quoteText = document.createElement("span");
        quoteText.textContent = message.reply_to.content || "Tệp đính kèm";
        quote.append(quoteSender, quoteText);
        quote.addEventListener("click", async () => {
            const room = currentRoom;
            let original = document.getElementById(`msg-${message.reply_to.id}`);
            if (!original) {
                try {
                    const originalMessage = await apiFetch(
                        `/messages/${encodeURIComponent(room)}/by-id/${encodeURIComponent(message.reply_to.id)}`,
                    );
                    if (room !== currentRoom) return;
                    renderMessage(originalMessage);
                    original = document.getElementById(`msg-${message.reply_to.id}`);
                } catch (error) {
                    console.error("Không thể mở tin nhắn được trả lời:", error);
                    return;
                }
            }
            if (original) {
                original.scrollIntoView({ behavior: "smooth", block: "center" });
                original.classList.add("message-reply-target");
                setTimeout(() => original.classList.remove("message-reply-target"), 1400);
            }
        });
        content.append(quote);
    }
    if (message.forwarded_from && !message.is_deleted) {
        const forwarded = document.createElement("div");
        forwarded.className = "message-forwarded-label";
        forwarded.textContent = `↪ Chuyển tiếp từ ${message.forwarded_from.sender || "thành viên"}`;
        content.append(forwarded);
    }
    if (isBotMessage && message.title && !message.is_deleted) {
        const title = document.createElement("strong");
        title.className = "bot-message-title";
        title.textContent = message.title;
        content.append(title);
    }
    if (message.is_deleted) {
        content.textContent = "Tin nhắn đã được thu hồi";
        content.classList.add("deleted");
    } else if (textVal.startsWith("/uploads/")) {
        if (textVal.match(/\.(jpeg|jpg|gif|png|webp)$/i)) {
            const img = document.createElement("img");
            img.alt = "Ảnh được chia sẻ trong cuộc trò chuyện";
            img.style.maxWidth = "260px";
            img.style.borderRadius = "8px";
            img.style.marginTop = "4px";
            img.style.display = "block";
            content.append(img);
            loadProtectedMedia(img, textVal);
        } else if (textVal.match(/\.(mp4|webm)$/i)) {
            const video = document.createElement("video");
            video.controls = !textVal.match(/\.webm$/i);
            video.preload = "metadata";
            video.style.maxWidth = "260px";
            video.style.borderRadius = "8px";
            video.style.marginTop = "4px";
            video.style.display = video.controls ? "block" : "none";
            if (!video.controls) {
                video.addEventListener("loadedmetadata", () => {
                    if (video.videoWidth === 0) {
                        createMessageAudioPlayer(content, video);
                        return;
                    }
                    video.controls = true;
                    video.style.display = "block";
                }, { once: true });
            }
            content.append(video);
            loadProtectedMedia(video, textVal);
        } else if (textVal.match(/\.(mp3|m4a|wav|ogg|weba)$/i)) {
            const audio = document.createElement("audio");
            audio.preload = "metadata";
            content.append(audio);
            createMessageAudioPlayer(content, audio);
            loadProtectedMedia(audio, textVal);
        } else {
            const body = document.createElement("span");
            body.textContent = textVal;
            content.append(body);
        }
    } else if (message.poll) {
        const card = document.createElement("div");
        card.className = "poll-card";
        renderPollCard(card, message._id, message.poll);
        content.append(card);
    } else {
        const body = document.createElement("span");
        appendTextWithMentions(body, textVal);
        if (message.is_edited) body.append(" (đã sửa)");
        content.append(body);
        const mentions = Array.isArray(message.mentions) ? message.mentions : [];
        if (mentions.includes(currentUsername) && !isSent) item.classList.add("mentions-me");
    }

    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = message.timestamp || "";
    if (isSent) {
        const receipt = document.createElement("span");
        receipt.className = "message-delivery-status";
        const readers = message.read_by ? Object.values(message.read_by) : [];
        const deliveredTo = Array.isArray(message.delivered_to) ? message.delivered_to : [];
        receipt.dataset.readers = JSON.stringify(readers);
        receipt.dataset.delivered = JSON.stringify(deliveredTo);
        if (readers.length) {
            receipt.textContent = currentRoom.startsWith("group_")
                ? `Đã xem (${readers.length})`
                : "Đã xem";
            receipt.classList.add("is-read");
        } else {
            receipt.textContent = deliveredTo.length
                ? currentRoom.startsWith("group_") ? `Đã nhận (${deliveredTo.length})` : "Đã nhận"
                : "Đã gửi";
        }
        meta.append(" · ", receipt);
    }
    item.append(content, meta);

    if (message._id && !message.is_deleted) {
        const reactions = document.createElement("div");
        reactions.className = "message-reactions";
        renderMessageReactions(reactions, message.reactions || []);
        item.append(reactions);

        const moreButton = document.createElement("button");
        moreButton.type = "button";
        moreButton.className = "msg-more-button";
        moreButton.textContent = "⋯";
        moreButton.setAttribute("aria-label", "Thêm thao tác tin nhắn");
        moreButton.setAttribute("aria-expanded", "false");

        const actions = document.createElement("div");
        actions.className = "msg-actions hidden";
        actions.addEventListener("click", (event) => {
            if (event.target instanceof Element && event.target.closest(".msg-reaction-toggle")) return;
            actions.classList.add("hidden");
            moreButton.setAttribute("aria-expanded", "false");
        });
        moreButton.addEventListener("click", () => {
            const opening = actions.classList.contains("hidden");
            messagesContainer.querySelectorAll(".msg-actions").forEach((menu) => {
                menu.classList.add("hidden");
                menu.parentElement?.querySelector(".msg-more-button")?.setAttribute("aria-expanded", "false");
            });
            actions.classList.toggle("hidden", !opening);
            moreButton.setAttribute("aria-expanded", String(opening));
        });
        const reply = document.createElement("button");
        reply.type = "button";
        reply.className = "msg-reply-action";
        reply.textContent = "Trả lời";
        reply.addEventListener("click", () => setPendingReply(message));
        actions.append(reply);
        const pinAction = document.createElement("button");
        pinAction.type = "button";
        pinAction.className = "msg-pin-action";
        pinAction.textContent = message.is_pinned ? "Bỏ ghim" : "📌 Ghim";
        pinAction.addEventListener("click", () => {
            if (socket?.readyState !== WebSocket.OPEN) return alert("Đang kết nối lại. Vui lòng thử lại.");
            const currentlyPinned = document.getElementById(`msg-${message._id}`)?.classList.contains("is-pinned");
            socket.send(JSON.stringify({
                type: "pin_message",
                message_id: message._id,
                pinned: !currentlyPinned,
            }));
        });
        actions.append(pinAction);
        if (!message.poll) {
            const forward = document.createElement("button");
            forward.type = "button";
            forward.className = "msg-forward-action";
            forward.textContent = "↪ Chuyển tiếp";
            forward.addEventListener("click", () => openForwardModal(message));
            actions.append(forward);
        }
        const reactionToggle = document.createElement("button");
        reactionToggle.type = "button";
        reactionToggle.className = "msg-reaction-toggle";
        reactionToggle.textContent = "☺ Phản ứng";
        reactionToggle.setAttribute("aria-expanded", "false");
        actions.append(reactionToggle);

        if (isSent && !textVal.startsWith("/uploads/")) {
            const edit = document.createElement("button");
            edit.type = "button";
            edit.textContent = "Sửa";
            edit.addEventListener("click", () => editMessage(message._id, message.content || ""));
            actions.append(edit);
        }
        if (isSent) {
            const remove = document.createElement("button");
            remove.type = "button";
            remove.textContent = "Thu hồi";
            remove.addEventListener("click", () => deleteMessage(message._id));
            actions.append(remove);
        }
        if (!currentRoom.startsWith("group_")) {
            const remember = document.createElement("button");
            remember.type = "button";
            remember.className = "save-memory-action";
            remember.textContent = "🌱 Lưu kỷ niệm";
            remember.addEventListener("click", () => openWorld(message));
            actions.append(remember);
        }
        const reactionPicker = document.createElement("div");
        reactionPicker.className = "msg-reaction-picker hidden";
        reactionToggle.addEventListener("click", () => {
            const opening = reactionPicker.classList.contains("hidden");
            reactionPicker.classList.toggle("hidden", !opening);
            reactionToggle.setAttribute("aria-expanded", String(opening));
        });
        for (const emoji of MESSAGE_REACTION_EMOJIS) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = emoji;
            button.setAttribute("aria-label", `Thả ${emoji}`);
            button.addEventListener("click", () => sendMessageReaction(message._id, emoji));
            reactionPicker.append(button);
        }
        actions.append(reactionPicker);
        item.append(actions, moreButton);
        item.append(moreButton);
    }
    messagesContainer.append(item);
}

function createMessageAudioPlayer(content, media) {
    content.classList.add("audio-message-content");
    media.style.display = "none";

    const player = document.createElement("div");
    player.className = "message-audio-player";
    player.setAttribute("role", "button");
    player.setAttribute("tabindex", "0");
    player.setAttribute("aria-label", "Phát âm thanh");

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "message-audio-toggle";
    toggle.textContent = "▶";
    toggle.setAttribute("aria-label", "Phát âm thanh");

    const track = document.createElement("div");
    track.className = "message-audio-track";
    const fill = document.createElement("span");
    fill.className = "message-audio-fill";
    fill.style.width = "0%";
    const time = document.createElement("span");
    time.className = "message-audio-time";
    time.textContent = "0:00";
    track.append(fill);
    player.append(toggle, track, time);
    content.append(player);

    const syncProgress = () => {
        if (!media.duration || Number.isNaN(media.duration)) {
            fill.style.width = "0%";
            time.textContent = "0:00";
            return;
        }
        fill.style.width = `${Math.min(100, Math.max(0, (media.currentTime / media.duration) * 100))}%`;
        const minutes = Math.floor(media.currentTime / 60);
        const seconds = Math.floor(media.currentTime % 60);
        time.textContent = `${minutes}:${String(seconds).padStart(2, "0")}`;
    };

    const updateToggleState = () => {
        toggle.textContent = media.paused ? "▶" : "❚❚";
        player.setAttribute("aria-label", media.paused ? "Phát âm thanh" : "Dừng âm thanh");
    };

    const togglePlayback = async () => {
        if (!media.src) return;
        if (media.paused) {
            try {
                await media.play();
            } catch (error) {
                console.error("Không thể phát âm thanh:", error);
            }
        } else {
            media.pause();
        }
        updateToggleState();
    };

    toggle.addEventListener("click", (event) => {
        event.stopPropagation();
        togglePlayback();
    });
    player.addEventListener("click", togglePlayback);
    player.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            togglePlayback();
        }
    });
    media.addEventListener("loadedmetadata", () => {
        if (!Number.isNaN(media.duration) && media.duration > 0) {
            const minutes = Math.floor(media.duration / 60);
            const seconds = Math.floor(media.duration % 60);
            time.textContent = `${minutes}:${String(seconds).padStart(2, "0")}`;
        }
    });
    media.addEventListener("timeupdate", syncProgress);
    media.addEventListener("play", updateToggleState);
    media.addEventListener("pause", updateToggleState);
    media.addEventListener("ended", () => {
        fill.style.width = "0%";
        time.textContent = "0:00";
        updateToggleState();
    });
    updateToggleState();
}

const MESSAGE_REACTION_EMOJIS = ["👍", "❤️", "😂", "😮", "😢", "🙏"];

function renderMessageReactions(container, reactions) {
    container.replaceChildren();
    for (const reaction of reactions || []) {
        if (!reaction || !MESSAGE_REACTION_EMOJIS.includes(reaction.emoji) || !reaction.count) continue;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "message-reaction";
        const selected = Array.isArray(reaction.users) && reaction.users.includes(currentUsername);
        if (selected) button.classList.add("selected");
        button.setAttribute("aria-pressed", String(selected));
        button.setAttribute("aria-label", `${reaction.emoji}, ${reaction.count} phản ứng`);
        button.textContent = `${reaction.emoji} ${reaction.count}`;
        button.addEventListener("click", () => {
            const messageId = container.closest(".msg")?.id?.replace(/^msg-/, "");
            if (messageId) sendMessageReaction(messageId, reaction.emoji);
        });
        container.append(button);
    }
}

function sendMessageReaction(messageId, emoji) {
    if (socket?.readyState !== WebSocket.OPEN) {
        alert("Đang kết nối lại. Vui lòng thử thả cảm xúc sau.");
        return;
    }
    socket.send(JSON.stringify({ type: "reaction", message_id: messageId, emoji }));
}

function showEmptyConversation(title, description, icon) {
    if (!messagesContainer) return;
    const emptyState = document.createElement("section");
    emptyState.className = "chat-thread-empty";
    const badge = document.createElement("span");
    badge.className = "chat-thread-empty-icon";
    badge.setAttribute("aria-hidden", "true");
    badge.textContent = icon;
    const heading = document.createElement("h2");
    heading.textContent = title;
    const detail = document.createElement("p");
    detail.textContent = description;
    emptyState.append(badge, heading, detail);
    messagesContainer.append(emptyState);
}

function clearMemorySource() {
    selectedMemoryMessageId = null;
    if (worldSourceText) worldSourceText.textContent = "";
    if (worldSourcePreview) worldSourcePreview.classList.add("hidden");
}

function addPerspectiveText(container, tagName, className, text) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    element.textContent = text;
    container.append(element);
    return element;
}

function renderPerspectiveTopics() {
    if (!perspectiveTopicList) return;
    perspectiveTopicList.replaceChildren();
    if (!perspectiveTopics.length) {
        addPerspectiveText(perspectiveTopicList, "p", "perspective-empty", "Nhóm chưa có chủ đề nào.");
        perspectiveTopicDetail?.replaceChildren();
        if (perspectiveTopicDetail) {
            addPerspectiveText(perspectiveTopicDetail, "p", "perspective-empty", "Tạo tình huống đầu tiên để cả nhóm cùng nhìn từ nhiều phía.");
        }
        return;
    }

    if (!perspectiveTopics.some((topic) => topic.id === selectedPerspectiveTopicId)) {
        selectedPerspectiveTopicId = perspectiveTopics[0].id;
    }
    for (const topic of perspectiveTopics) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `perspective-topic-item${topic.id === selectedPerspectiveTopicId ? " active" : ""}`;
        button.addEventListener("click", () => {
            selectedPerspectiveTopicId = topic.id;
            renderPerspectiveTopics();
        });
        addPerspectiveText(button, "strong", "", topic.title);
        addPerspectiveText(
            button,
            "span",
            "",
            topic.status === "revealed"
                ? "Đã mở gương"
                : `${topic.submitted_count}/${topic.member_count} người đã gửi`,
        );
        perspectiveTopicList.append(button);
    }
    renderPerspectiveTopicDetail(
        perspectiveTopics.find((topic) => topic.id === selectedPerspectiveTopicId),
    );
}

function renderPerspectiveTopicDetail(topic) {
    if (!perspectiveTopicDetail || !topic) return;
    perspectiveTopicDetail.replaceChildren();
    addPerspectiveText(perspectiveTopicDetail, "h3", "perspective-detail-title", topic.title);
    addPerspectiveText(perspectiveTopicDetail, "p", "perspective-situation", topic.situation);
    addPerspectiveText(
        perspectiveTopicDetail,
        "p",
        "perspective-progress",
        topic.status === "revealed"
            ? "Mọi người đã gửi xong — các góc nhìn được mở cùng lúc."
            : `${topic.submitted_count}/${topic.member_count} thành viên đã gửi. Nội dung của người khác vẫn được giữ kín.`,
    );

    if (topic.status !== "revealed") {
        const role = topic.own_role;
        if (role) {
            const roleCard = document.createElement("section");
            roleCard.className = "perspective-role-card";
            addPerspectiveText(roleCard, "strong", "", `Vai của bạn: ${role.name}`);
            addPerspectiveText(roleCard, "p", "", role.prompt);
            perspectiveTopicDetail.append(roleCard);
        }
        const form = document.createElement("form");
        form.className = "perspective-response-form";
        const directionLabel = addPerspectiveText(form, "label", "", "Hướng nhìn nổi bật (không bắt buộc)");
        const directionInput = document.createElement("input");
        directionInput.name = "direction";
        directionInput.maxLength = 100;
        directionInput.placeholder = "Ví dụ: ưu tiên việc học, tìm phương án dung hòa...";
        directionInput.value = topic.own_response?.direction || "";
        directionLabel.htmlFor = "perspective-response-direction";
        directionInput.id = "perspective-response-direction";
        const answerLabel = addPerspectiveText(form, "label", "", "Suy nghĩ trong vai được giao");
        const answerInput = document.createElement("textarea");
        answerInput.name = "answer";
        answerInput.maxLength = 2000;
        answerInput.rows = 4;
        answerInput.required = true;
        answerInput.placeholder = "Bạn sẽ cảm thấy, ưu tiên hoặc khuyên điều gì trong vai này?";
        answerInput.value = topic.own_response?.answer || "";
        answerLabel.htmlFor = "perspective-response-answer";
        answerInput.id = "perspective-response-answer";
        const assumptionLabel = addPerspectiveText(form, "label", "", "Giả định hoặc rủi ro có thể bị bỏ sót (không bắt buộc)");
        const assumptionInput = document.createElement("textarea");
        assumptionInput.name = "assumption";
        assumptionInput.maxLength = 500;
        assumptionInput.rows = 2;
        assumptionInput.placeholder = "Một điều người gửi có thể chưa cân nhắc...";
        assumptionInput.value = topic.own_response?.assumption || "";
        assumptionLabel.htmlFor = "perspective-response-assumption";
        assumptionInput.id = "perspective-response-assumption";
        const submit = document.createElement("button");
        submit.type = "submit";
        submit.className = "btn-telegram";
        submit.textContent = topic.own_submitted ? "Cập nhật câu trả lời kín" : "Gửi câu trả lời kín";
        form.append(directionInput, answerInput, assumptionInput, submit);
        if (topic.own_submitted) {
            addPerspectiveText(form, "p", "perspective-private-note", "Chỉ bạn thấy câu trả lời này cho đến khi tất cả thành viên gửi.");
        }
        form.addEventListener("submit", async (event) => {
            event.preventDefault();
            const groupId = currentRoom;
            submit.disabled = true;
            if (perspectiveFeedback) {
                perspectiveFeedback.textContent = "Đang gửi câu trả lời...";
                perspectiveFeedback.classList.remove("error");
            }
            try {
                await apiFetch(
                    `/groups/${encodeURIComponent(groupId)}/perspective-topics/${encodeURIComponent(topic.id)}/responses`,
                    {
                        method: "POST",
                        body: JSON.stringify({
                            direction: directionInput.value.trim(),
                            answer: answerInput.value.trim(),
                            assumption: assumptionInput.value.trim(),
                        }),
                    },
                );
                if (groupId !== currentRoom) return;
                await refreshPerspectiveTopics();
                if (perspectiveFeedback) {
                    perspectiveFeedback.textContent = "Đã lưu riêng câu trả lời của bạn.";
                }
            } catch (error) {
                if (perspectiveFeedback) {
                    perspectiveFeedback.textContent = error.message || "Không thể gửi câu trả lời.";
                    perspectiveFeedback.classList.add("error");
                }
            } finally {
                submit.disabled = false;
            }
        });
        perspectiveTopicDetail.append(form);
        return;
    }

    const initialThought = document.createElement("section");
    initialThought.className = "perspective-initial-thought";
    addPerspectiveText(initialThought, "h4", "", `Suy nghĩ ban đầu của ${topic.creator}`);
    addPerspectiveText(initialThought, "p", "", topic.initial_thought);
    perspectiveTopicDetail.append(initialThought);

    const map = topic.map || { common_words: [], directions: [] };
    const mapSection = document.createElement("section");
    mapSection.className = "perspective-map";
    addPerspectiveText(mapSection, "h4", "", "Bản đồ thấu hiểu");
    addPerspectiveText(
        mapSection,
        "p",
        "perspective-map-note",
        "Tổng hợp minh bạch từ cụm từ lặp lại và hướng nhìn do thành viên tự ghi — không dùng AI hay đưa ra lời khuyên.",
    );
    const commonWords = map.common_words || [];
    addPerspectiveText(
        mapSection,
        "h5",
        "",
        commonWords.length ? "Điểm chung được nhắc đến" : "Chưa có từ khóa trùng lặp rõ ràng",
    );
    if (commonWords.length) {
        addPerspectiveText(mapSection, "p", "perspective-tags", commonWords.map((item) => item.word).join(" · "));
    }
    const directions = map.directions || [];
    const sharedDirections = directions.filter((item) => item.roles.length > 1);
    const differingDirections = directions.filter((item) => item.roles.length === 1);
    addPerspectiveText(mapSection, "h5", "", "Hướng nhìn trùng nhau");
    addPerspectiveText(
        mapSection,
        "p",
        "perspective-map-line",
        sharedDirections.length
            ? sharedDirections.map((item) => `${item.label} (${item.roles.join(", ")})`).join(" · ")
            : "Chưa có hướng nhìn nào được ghi giống nhau.",
    );
    addPerspectiveText(mapSection, "h5", "", "Những hướng nhìn khác nhau");
    addPerspectiveText(
        mapSection,
        "p",
        "perspective-map-line",
        differingDirections.length
            ? differingDirections.map((item) => `${item.label} — ${item.roles[0]}`).join(" · ")
            : "Không có hướng nhìn khác biệt được ghi nhận.",
    );
    const perspectives = topic.perspectives || [];
    const assumptions = perspectives.filter((item) => item.assumption);
    addPerspectiveText(mapSection, "h5", "", "Giả định và rủi ro nhóm bổ sung");
    if (assumptions.length) {
        const assumptionList = document.createElement("ul");
        for (const item of assumptions) {
            addPerspectiveText(assumptionList, "li", "", `${item.role}: ${item.assumption}`);
        }
        mapSection.append(assumptionList);
    } else {
        addPerspectiveText(mapSection, "p", "perspective-map-line", "Nhóm chưa ghi giả định hoặc rủi ro bổ sung.");
    }
    perspectiveTopicDetail.append(mapSection);

    const perspectivesSection = document.createElement("section");
    perspectivesSection.className = "perspective-revealed-list";
    addPerspectiveText(perspectivesSection, "h4", "", "Các góc nhìn của nhóm");
    for (const item of perspectives) {
        const card = document.createElement("article");
        card.className = "perspective-answer-card";
        addPerspectiveText(card, "h5", "", `${item.role} · ${item.username}`);
        addPerspectiveText(card, "p", "", item.answer);
        perspectivesSection.append(card);
    }
    perspectiveTopicDetail.append(perspectivesSection);
}

async function openPerspectiveModal() {
    if (!currentRoom.startsWith("group_") || !perspectiveModal) return;
    perspectiveModal.classList.remove("hidden");
    if (perspectiveCreateForm) perspectiveCreateForm.classList.add("hidden");
    if (perspectiveFeedback) {
        perspectiveFeedback.textContent = "";
        perspectiveFeedback.classList.remove("error");
    }
    await refreshPerspectiveTopics();
    if (!perspectiveRefreshTimer) {
        perspectiveRefreshTimer = setInterval(() => {
            if (perspectiveModal && !perspectiveModal.classList.contains("hidden")) {
                refreshPerspectiveTopics();
            }
        }, 5000);
    }
}

async function refreshPerspectiveTopics() {
    const groupId = currentRoom;
    if (!groupId.startsWith("group_")) return;
    try {
        const topics = await apiFetch(`/groups/${encodeURIComponent(groupId)}/perspective-topics`);
        if (groupId !== currentRoom || !perspectiveModal || perspectiveModal.classList.contains("hidden")) return;
        perspectiveTopics = topics;
        renderPerspectiveTopics();
        if (perspectiveFeedback?.classList.contains("error")) {
            perspectiveFeedback.textContent = "";
            perspectiveFeedback.classList.remove("error");
        }
    } catch (error) {
        if (groupId !== currentRoom) return;
        console.error("Không thể tải các chủ đề đổi góc nhìn:", error);
        if (perspectiveFeedback) {
            perspectiveFeedback.textContent = error.message || "Không thể tải các chủ đề đổi góc nhìn.";
            perspectiveFeedback.classList.add("error");
        }
    }
}

async function openWorld(message = null) {
    if (!currentTargetUser) return;
    stopSharedPetRefresh();
    if (worldMemoryForm) worldMemoryForm.reset();
    if (worldFeedback) {
        worldFeedback.textContent = "";
        worldFeedback.classList.remove("error");
    }
    clearMemorySource();
    if (message?._id) {
        selectedMemoryMessageId = message._id;
        if (worldSourceText) worldSourceText.textContent = message.content || "";
        if (worldSourcePreview) worldSourcePreview.classList.remove("hidden");
    }
    if (worldModal) worldModal.classList.remove("hidden");
    await refreshWorld();
    stopSharedPetRefresh();
    sharedPetRefreshTimer = window.setInterval(refreshSharedPet, 60000);
}

async function refreshWorld() {
    const targetUser = currentTargetUser;
    if (!targetUser || !worldFeedback) return;
    worldFeedback.textContent = "Đang tải thế giới...";
    worldFeedback.classList.remove("error");
    try {
        const timezoneOffset = new Date().getTimezoneOffset();
        const data = await apiFetch(
            `/world/${encodeURIComponent(targetUser)}?timezone_offset_minutes=${timezoneOffset}`,
        );
        if (targetUser !== currentTargetUser) return;
        document.getElementById("world-title").textContent = `${currentUsername} & ${targetUser}`;
        document.getElementById("world-landmark").textContent = data.world.landmark;
        document.getElementById("world-description").textContent = data.world.description;
        document.getElementById("world-stage-name").textContent = data.world.name;
        document.getElementById("world-stage-level").textContent = `Cấp ${data.world.level}`;
        const progressFill = document.getElementById("world-progress-fill");
        progressFill.style.width = `${Math.max(0, Math.min(100, data.world.progress))}%`;
        document.querySelector(".world-progress-track").setAttribute("aria-valuenow", data.world.progress);
        document.querySelector(".world-progress-track").setAttribute("aria-valuemin", "0");
        document.querySelector(".world-progress-track").setAttribute("aria-valuemax", "100");
        document.getElementById("world-progress-label").textContent = data.world.next_threshold === null ?
            "Thế giới đã đạt cấp cao nhất hiện tại." :
            `Thêm ${data.world.next_threshold - data.world.score} điểm chung để mở cột mốc tiếp theo.`;
        document.getElementById("world-message-count").textContent = data.stats.messages;
        document.getElementById("world-game-count").textContent = data.stats.games;
        document.getElementById("world-memory-count").textContent = data.stats.memories;
        renderSharedPet(data.pet);
        renderWorldMemories(data.memories, data.memories_truncated);
        worldFeedback.textContent = "";
    } catch (error) {
        if (targetUser !== currentTargetUser) return;
        worldFeedback.textContent = error.message || "Không thể tải thế giới chung.";
        worldFeedback.classList.add("error");
    }
}

function stopSharedPetRefresh() {
    if (sharedPetRefreshTimer) window.clearInterval(sharedPetRefreshTimer);
    sharedPetRefreshTimer = null;
}

async function refreshSharedPet() {
    const targetUser = currentTargetUser;
    if (!targetUser || !worldModal || worldModal.classList.contains("hidden")) return;
    try {
        const timezoneOffset = new Date().getTimezoneOffset();
        const data = await apiFetch(
            `/world/${encodeURIComponent(targetUser)}/pet?timezone_offset_minutes=${timezoneOffset}`,
        );
        if (targetUser === currentTargetUser) renderSharedPet(data.pet);
    } catch (error) {
        console.error("Không thể cập nhật nhu cầu của thú cưng:", error);
    }
}

function renderSharedPet(pet) {
    if (!sharedPetCard || !sharedPetCreateForm) return;
    sharedPetCard.replaceChildren();
    sharedPetCreateForm.classList.toggle("hidden", Boolean(pet));

    if (!pet) {
        const empty = document.createElement("p");
        empty.className = "shared-pet-empty";
        empty.textContent = "Chưa có bé nào ở đây. Hai bạn cùng nhận nuôi một sinh vật nhỏ nhé!";
        sharedPetCard.append(empty);
        return;
    }

    const hero = document.createElement("div");
    hero.className = "shared-pet-hero";
    const stage = document.createElement("div");
    stage.className = `shared-pet-stage ${pet.activity || "curious"}`;
    stage.setAttribute("role", "img");
    stage.setAttribute("aria-label", `${pet.name} ${pet.activity === "sleeping" ? "đang ngủ" : "đang hoạt động"}`);
    const avatar = document.createElement("span");
    avatar.className = "shared-pet-avatar";
    avatar.textContent = pet.emoji;
    avatar.setAttribute("aria-hidden", "true");
    stage.append(avatar);
    const details = document.createElement("div");
    details.className = "shared-pet-details";
    const name = document.createElement("h4");
    name.textContent = pet.name;
    const species = document.createElement("p");
    const activityLabels = {
        sleeping: "đang ngủ",
        playful: "tỉnh táo và muốn chơi",
        resting: "đang nghỉ ngơi",
        curious: "đang tò mò khám phá",
    };
    species.textContent = `${pet.species_label} · Cấp ${pet.level} · ${activityLabels[pet.activity] || activityLabels.curious}`;
    details.append(name, species);
    hero.append(stage, details);

    const progressTrack = document.createElement("div");
    progressTrack.className = "shared-pet-progress";
    progressTrack.setAttribute("role", "progressbar");
    progressTrack.setAttribute("aria-label", `Kinh nghiệm của ${pet.name}`);
    progressTrack.setAttribute("aria-valuenow", String(pet.experience_in_level));
    progressTrack.setAttribute("aria-valuemin", "0");
    progressTrack.setAttribute("aria-valuemax", "50");
    const progressFill = document.createElement("span");
    progressFill.style.width = `${pet.experience_in_level * 2}%`;
    progressTrack.append(progressFill);

    const stats = document.createElement("p");
    stats.className = "shared-pet-stats";
    stats.textContent = `💚 Thân thiết ${pet.affection} · ✨ ${pet.experience} kinh nghiệm · 🤝 ${pet.interactions} lần cùng chăm`;

    const needs = document.createElement("div");
    needs.className = "shared-pet-needs";
    const needLabels = [
        ["hunger", "🍲 No bụng"],
        ["energy", "⚡ Năng lượng"],
        ["happiness", "😊 Vui vẻ"],
        ["cleanliness", "🫧 Sạch sẽ"],
    ];
    for (const [key, label] of needLabels) {
        const row = document.createElement("div");
        row.className = "shared-pet-need";
        const heading = document.createElement("div");
        heading.className = "shared-pet-need-heading";
        const title = document.createElement("span");
        title.textContent = label;
        const value = Math.max(0, Math.min(100, Number(pet.needs?.[key] ?? 0)));
        const percentage = document.createElement("span");
        percentage.textContent = `${Math.round(value)}%`;
        heading.append(title, percentage);
        const track = document.createElement("div");
        track.className = "shared-pet-need-track";
        track.setAttribute("role", "progressbar");
        track.setAttribute("aria-label", label);
        track.setAttribute("aria-valuenow", String(Math.round(value)));
        track.setAttribute("aria-valuemin", "0");
        track.setAttribute("aria-valuemax", "100");
        const fill = document.createElement("span");
        fill.style.width = `${value}%`;
        if (value < 30) fill.classList.add("low");
        track.append(fill);
        row.append(heading, track);
        needs.append(row);
    }

    const mood = document.createElement("p");
    mood.className = "shared-pet-mood";
    mood.textContent = pet.mood || `${pet.name} đang tò mò khám phá.`;

    const actions = document.createElement("div");
    actions.className = "shared-pet-actions";
    for (const [action, label] of [
        ["feed", "🍓 Cho ăn"],
        ["play", "🎾 Chơi"],
        ["pet", "🫳 Vuốt ve"],
        ["groom", "🪮 Chải lông"],
    ]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "shared-pet-action";
        button.dataset.petAction = action;
        button.textContent = label;
        if (pet.sleeping && action !== "pet") {
            button.disabled = true;
            button.title = "Bé đang ngủ; để bé nghỉ nhé.";
        }
        actions.append(button);
    }
    sharedPetCard.append(hero, progressTrack, needs, stats, mood, actions);
}

async function interactWithSharedPet(action) {
    const targetUser = currentTargetUser;
    if (!targetUser) return;
    const actionButtons = sharedPetCard?.querySelectorAll("[data-pet-action]");
    actionButtons?.forEach((button) => { button.disabled = true; });
    if (worldFeedback) {
        worldFeedback.textContent = "Đang chăm bé...";
        worldFeedback.classList.remove("error");
    }
    try {
        const result = await apiFetch(`/world/${encodeURIComponent(targetUser)}/pet/actions`, {
            method: "POST",
            body: JSON.stringify({
                action,
                timezone_offset_minutes: new Date().getTimezoneOffset(),
            }),
        });
        if (targetUser !== currentTargetUser) return;
        renderSharedPet(result.pet);
        if (worldFeedback) worldFeedback.textContent = result.message;
    } catch (error) {
        if (targetUser !== currentTargetUser) return;
        if (worldFeedback) {
            worldFeedback.textContent = error.message || "Không thể chăm thú cưng lúc này.";
            worldFeedback.classList.add("error");
        }
        actionButtons?.forEach((button) => { button.disabled = false; });
    }
}

if (sharedPetCard) {
    sharedPetCard.addEventListener("click", (event) => {
        const button = event.target.closest("[data-pet-action]");
        if (button && sharedPetCard.contains(button)) interactWithSharedPet(button.dataset.petAction);
    });
}

if (sharedPetCreateForm) {
    sharedPetCreateForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const targetUser = currentTargetUser;
        if (!targetUser) return;
        const createButton = document.getElementById("shared-pet-create-btn");
        createButton.disabled = true;
        if (worldFeedback) {
            worldFeedback.textContent = "Đang chuẩn bị chỗ ở cho bé...";
            worldFeedback.classList.remove("error");
        }
        try {
            const result = await apiFetch(`/world/${encodeURIComponent(targetUser)}/pet`, {
                method: "POST",
                body: JSON.stringify({
                    name: sharedPetName.value.trim(),
                    species: sharedPetSpecies.value,
                    timezone_offset_minutes: new Date().getTimezoneOffset(),
                }),
            });
            if (targetUser !== currentTargetUser) return;
            renderSharedPet(result.pet);
            if (worldFeedback) worldFeedback.textContent = `Chào mừng ${result.pet.name} đến với hai bạn!`;
        } catch (error) {
            if (targetUser === currentTargetUser && worldFeedback) {
                worldFeedback.textContent = error.message || "Không thể nhận nuôi thú cưng.";
                worldFeedback.classList.add("error");
            }
        } finally {
            createButton.disabled = false;
        }
    });
}

function renderWorldMemories(memories, truncated) {
    if (!worldMemories) return;
    worldMemories.replaceChildren();
    if (!memories.length) {
        const empty = document.createElement("p");
        empty.className = "world-empty-memories";
        empty.textContent = "Chưa có kỷ niệm nào. Hãy lưu điều đầu tiên mà hai bạn muốn nhớ!";
        worldMemories.append(empty);
        return;
    }
    for (const memory of memories) {
        const card = document.createElement("article");
        card.className = "world-memory-card";
        const title = document.createElement("h4");
        title.textContent = memory.title;
        card.append(title);
        if (memory.note) {
            const note = document.createElement("p");
            note.textContent = memory.note;
            card.append(note);
        }
        if (memory.source_excerpt) {
            const excerpt = document.createElement("blockquote");
            excerpt.textContent = `“${memory.source_excerpt}”`;
            card.append(excerpt);
        }
        const meta = document.createElement("div");
        meta.className = "world-memory-meta";
        const date = memory.created_at ? new Date(memory.created_at) : null;
        const dateLabel = date && !Number.isNaN(date.valueOf()) ?
            date.toLocaleString("vi-VN", { dateStyle: "medium", timeStyle: "short" }) : "";
        meta.textContent = `${memory.created_by}${dateLabel ? ` · ${dateLabel}` : ""}`;
        card.append(meta);
        if (memory.created_by === currentUsername) {
            const remove = document.createElement("button");
            remove.type = "button";
            remove.className = "world-memory-delete";
            remove.textContent = "Xóa";
            remove.addEventListener("click", () => deleteWorldMemory(memory.id));
            card.append(remove);
        }
        worldMemories.append(card);
    }
    if (truncated) {
        const notice = document.createElement("p");
        notice.className = "world-empty-memories";
        notice.textContent = "Đang hiển thị 50 kỷ niệm gần nhất.";
        worldMemories.append(notice);
    }
}

if (worldOpenButton) worldOpenButton.addEventListener("click", () => openWorld());
if (perspectiveOpenButton) perspectiveOpenButton.addEventListener("click", openPerspectiveModal);
const perspectiveCloseButton = document.getElementById("perspective-close-btn");
const perspectiveNewTopicButton = document.getElementById("perspective-new-topic-btn");
const perspectiveCancelCreateButton = document.getElementById("perspective-cancel-create-btn");
if (perspectiveCloseButton) {
    perspectiveCloseButton.addEventListener("click", () => {
        perspectiveModal.classList.add("hidden");
        if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
        perspectiveRefreshTimer = null;
    });
}
if (perspectiveModal) {
    perspectiveModal.addEventListener("click", (event) => {
        if (event.target === perspectiveModal) {
            perspectiveModal.classList.add("hidden");
            if (perspectiveRefreshTimer) clearInterval(perspectiveRefreshTimer);
            perspectiveRefreshTimer = null;
        }
    });
}
if (perspectiveNewTopicButton && perspectiveCreateForm) {
    perspectiveNewTopicButton.addEventListener("click", () => {
        perspectiveCreateForm.reset();
        perspectiveCreateForm.classList.remove("hidden");
        perspectiveTopicTitle?.focus();
    });
}
if (perspectiveCancelCreateButton && perspectiveCreateForm) {
    perspectiveCancelCreateButton.addEventListener("click", () => {
        perspectiveCreateForm.classList.add("hidden");
    });
}
if (perspectiveCreateForm) {
    perspectiveCreateForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const groupId = currentRoom;
        const submitButton = perspectiveCreateForm.querySelector('button[type="submit"]');
        submitButton.disabled = true;
        if (perspectiveFeedback) {
            perspectiveFeedback.textContent = "Đang tạo chủ đề...";
            perspectiveFeedback.classList.remove("error");
        }
        try {
            const topic = await apiFetch(`/groups/${encodeURIComponent(groupId)}/perspective-topics`, {
                method: "POST",
                body: JSON.stringify({
                    title: perspectiveTopicTitle.value.trim(),
                    situation: perspectiveTopicSituation.value.trim(),
                    initial_thought: perspectiveTopicThought.value.trim(),
                }),
            });
            if (groupId !== currentRoom) return;
            selectedPerspectiveTopicId = topic.id;
            perspectiveCreateForm.reset();
            perspectiveCreateForm.classList.add("hidden");
            await refreshPerspectiveTopics();
            if (perspectiveFeedback) perspectiveFeedback.textContent = "Chủ đề đã tạo. Mỗi thành viên sẽ thấy vai được giao cho mình.";
        } catch (error) {
            if (perspectiveFeedback) {
                perspectiveFeedback.textContent = error.message || "Không thể tạo chủ đề.";
                perspectiveFeedback.classList.add("error");
            }
        } finally {
            submitButton.disabled = false;
        }
    });
}
const worldCloseBtn = document.getElementById("world-close-btn");
if (worldCloseBtn) {
    worldCloseBtn.addEventListener("click", () => {
        if (worldModal) worldModal.classList.add("hidden");
        stopSharedPetRefresh();
    });
}
if (worldModal) {
    worldModal.addEventListener("click", (event) => {
        if (event.target === worldModal) {
            worldModal.classList.add("hidden");
            stopSharedPetRefresh();
        }
    });
}
const clearSourceBtn = document.getElementById("world-clear-source-btn");
if (clearSourceBtn) clearSourceBtn.addEventListener("click", clearMemorySource);

if (worldMemoryForm) {
    worldMemoryForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const targetUser = currentTargetUser;
        const saveButton = document.getElementById("world-memory-save-btn");
        const payload = {
            title: worldMemoryTitle.value.trim(),
            note: worldMemoryNote.value.trim(),
            message_id: selectedMemoryMessageId,
        };
        if (saveButton) saveButton.disabled = true;
        if (worldFeedback) {
            worldFeedback.textContent = "Đang lưu kỷ niệm...";
            worldFeedback.classList.remove("error");
        }
        try {
            await apiFetch(`/world/${encodeURIComponent(targetUser)}/memories`, {
                method: "POST",
                body: JSON.stringify(payload),
            });
            if (targetUser !== currentTargetUser) return;
            worldMemoryForm.reset();
            clearMemorySource();
            if (worldFeedback) worldFeedback.textContent = "Đã lưu kỷ niệm vào thế giới chung.";
            await refreshWorld();
        } catch (error) {
            if (worldFeedback) {
                worldFeedback.textContent = error.message || "Không thể lưu kỷ niệm.";
                worldFeedback.classList.add("error");
            }
        } finally {
            if (saveButton) saveButton.disabled = false;
        }
    });
}

async function deleteWorldMemory(memoryId) {
    if (!confirm(window.KaratI18n ? window.KaratI18n.t("Xóa kỷ niệm này khỏi thế giới chung?") : "Xóa kỷ niệm này khỏi thế giới chung?")) return;
    try {
        await apiFetch(`/world/${encodeURIComponent(currentTargetUser)}/memories/${encodeURIComponent(memoryId)}`, {
            method: "DELETE",
        });
        await refreshWorld();
    } catch (error) {
        if (worldFeedback) {
            worldFeedback.textContent = error.message || "Không thể xóa kỷ niệm.";
            worldFeedback.classList.add("error");
        }
    }
}

function editMessage(messageId, oldContent) {
    const newContent = prompt(window.KaratI18n ? window.KaratI18n.t("Nhập nội dung mới:") : "Nhập nội dung mới:", oldContent.replace(/ \(đã sửa\)$/, ""));
    if (!newContent?.trim() || newContent.trim() === oldContent.replace(/ \(đã sửa\)$/, "")) return;
    if (socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({
            type: "edit_message",
            message_id: messageId,
            new_content: newContent.trim(),
        }));
    }
}

function deleteMessage(messageId) {
    if (confirm(window.KaratI18n ? window.KaratI18n.t("Thu hồi tin nhắn này?") : "Thu hồi tin nhắn này?") && socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: "delete_message", message_id: messageId }));
    }
}

function setPendingReply(message) {
    pendingReply = {
        id: message._id,
        sender: message.sender || "Tin nhắn",
        content: message.is_deleted
            ? "Tin nhắn đã được thu hồi"
            : message.content?.startsWith("/uploads/")
                ? "Tệp đính kèm"
                : (message.content || "").slice(0, 240),
    };
    if (replyComposerSender) replyComposerSender.textContent = `Đang trả lời ${pendingReply.sender}`;
    if (replyComposerText) replyComposerText.textContent = pendingReply.content || "Tệp đính kèm";
    replyComposerPreview?.classList.remove("hidden");
    messageInput?.focus();
}

function clearPendingReply() {
    pendingReply = null;
    replyComposerPreview?.classList.add("hidden");
}

function scrollToBottom() {
    if (messagesContainer) messagesContainer.scrollTop = messagesContainer.scrollHeight;
}

function sendMessage() {
    if (!currentRoom) return alert("Vui lòng chọn một người để nhắn tin.");
    const content = messageInput.value.trim();
    if (!content) return;
    if (content.length > 2000) return alert("Tin nhắn không được dài quá 2000 ký tự.");
    if (socket?.readyState !== WebSocket.OPEN) return alert("Đang kết nối lại. Vui lòng thử gửi lại.");
    socket.send(JSON.stringify({
        type: "chat",
        content,
        ...(pendingReply ? { reply_to: pendingReply.id } : {}),
    }));
    messageInput.value = "";
    clearPendingReply();
}

function openMessageSearch() {
    if (!currentRoom) {
        alert("Hãy chọn một cuộc trò chuyện trước khi tìm tin nhắn.");
        return;
    }
    if (messageSearchModal) messageSearchModal.classList.remove("hidden");
    messageSearchQuery?.focus();
    if (messageSearchStatus) messageSearchStatus.textContent = "";
    messageSearchResults?.replaceChildren();
}

if (messageSearchOpenButton) messageSearchOpenButton.addEventListener("click", openMessageSearch);
const messageSearchCloseButton = document.getElementById("message-search-close-btn");
if (messageSearchCloseButton) {
    messageSearchCloseButton.addEventListener("click", () => messageSearchModal?.classList.add("hidden"));
}
if (messageSearchModal) {
    messageSearchModal.addEventListener("click", (event) => {
        if (event.target === messageSearchModal) messageSearchModal.classList.add("hidden");
    });
}
if (messageSearchForm) {
    messageSearchForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const room = currentRoom;
        const query = messageSearchQuery.value.trim();
        if (query.length < 2) return;
        const params = new URLSearchParams({ q: query });
        if (messageSearchSender.value.trim()) params.set("sender", messageSearchSender.value.trim());
        if (messageSearchFrom.value) params.set("date_from", messageSearchFrom.value);
        if (messageSearchTo.value) params.set("date_to", messageSearchTo.value);
        if (messageSearchStatus) messageSearchStatus.textContent = "Đang tìm...";
        messageSearchResults?.replaceChildren();
        try {
            const results = await apiFetch(`/messages/${encodeURIComponent(room)}/search?${params}`);
            if (room !== currentRoom) return;
            if (messageSearchStatus) {
                messageSearchStatus.textContent = results.length
                    ? `Tìm thấy ${results.length}${results.length === 50 ? " tin nhắn (tối đa 50 kết quả)" : " tin nhắn"}.`
                    : "Không tìm thấy tin nhắn phù hợp.";
            }
            for (const result of results) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "message-search-result";
                const sender = document.createElement("strong");
                sender.textContent = result.sender || "Thành viên";
                const text = document.createElement("span");
                text.textContent = result.content || "";
                const time = document.createElement("small");
                const date = result.created_at ? new Date(result.created_at) : null;
                time.textContent = `${result.timestamp || ""}${date && !Number.isNaN(date.valueOf())
                    ? ` · ${date.toLocaleDateString("vi-VN")}` : ""}`;
                button.append(sender, text, time);
                button.addEventListener("click", () => {
                    if (!document.getElementById(`msg-${result._id}`)) renderMessage(result);
                    const message = document.getElementById(`msg-${result._id}`);
                    message?.scrollIntoView({ behavior: "smooth", block: "center" });
                    message?.classList.add("message-reply-target");
                    setTimeout(() => message?.classList.remove("message-reply-target"), 1400);
                    messageSearchModal.classList.add("hidden");
                });
                messageSearchResults.append(button);
            }
        } catch (error) {
            if (messageSearchStatus) messageSearchStatus.textContent = error.message || "Không thể tìm tin nhắn.";
        }
    });
}
if (replyComposerCancel) replyComposerCancel.addEventListener("click", clearPendingReply);


// ===== Bình chọn, chuyển tiếp, nhắc tên (@mention) =====
function appendTextWithMentions(container, text) {
    const pattern = /(?<![A-Za-z0-9_.-])@([A-Za-z0-9_.-]{3,30})/g;
    let lastIndex = 0;
    for (const match of String(text || "").matchAll(pattern)) {
        if (match.index > lastIndex) container.append(text.slice(lastIndex, match.index));
        const mention = document.createElement("span");
        const name = match[1].replace(/[.-]+$/, "");
        mention.className = `mention${name === currentUsername ? " mention-me" : ""}`;
        mention.textContent = `@${name}`;
        container.append(mention);
        lastIndex = match.index + 1 + name.length;
    }
    if (lastIndex < text.length) container.append(text.slice(lastIndex));
}

function renderPollCard(card, messageId, poll) {
    card.replaceChildren();
    const question = document.createElement("strong");
    question.className = "poll-question";
    question.textContent = `📊 ${poll.question || "Bình chọn"}`;
    card.append(question);
    const total = poll.total_votes || 0;
    const myVote = poll.votes ? poll.votes[currentUsername] : null;
    for (const option of poll.options || []) {
        const percent = total ? Math.round((option.votes / total) * 100) : 0;
        const button = document.createElement("button");
        button.type = "button";
        button.className = `poll-option${myVote === option.id ? " selected" : ""}`;
        button.disabled = Boolean(poll.closed);
        button.setAttribute("aria-pressed", String(myVote === option.id));
        const fill = document.createElement("span");
        fill.className = "poll-option-fill";
        fill.style.width = `${percent}%`;
        const label = document.createElement("span");
        label.className = "poll-option-label";
        label.textContent = `${myVote === option.id ? "✓ " : ""}${option.text}`;
        const stats = document.createElement("span");
        stats.className = "poll-option-stats";
        stats.textContent = `${percent}% · ${option.votes} phiếu`;
        button.append(fill, label, stats);
        button.addEventListener("click", async () => {
            try {
                const result = await apiFetch(
                    `/messages/${encodeURIComponent(currentRoom)}/polls/${encodeURIComponent(messageId)}/vote`,
                    { method: "POST", body: JSON.stringify({ option_id: option.id }) },
                );
                if (result.poll) renderPollCard(card, messageId, result.poll);
            } catch (error) {
                alert(error.message || "Không thể bỏ phiếu.");
            }
        });
        card.append(button);
    }
    const footer = document.createElement("div");
    footer.className = "poll-footer";
    const summary = document.createElement("span");
    summary.textContent = poll.closed
        ? `Đã đóng · ${total} phiếu`
        : `${total} phiếu · bấm để ${myVote ? "đổi phiếu" : "bỏ phiếu"}`;
    footer.append(summary);
    if (!poll.closed && poll.created_by === currentUsername) {
        const close = document.createElement("button");
        close.type = "button";
        close.className = "poll-close-btn";
        close.textContent = "Đóng bình chọn";
        close.addEventListener("click", async () => {
            try {
                const result = await apiFetch(
                    `/messages/${encodeURIComponent(currentRoom)}/polls/${encodeURIComponent(messageId)}/close`,
                    { method: "POST" },
                );
                if (result.poll) renderPollCard(card, messageId, result.poll);
            } catch (error) {
                alert(error.message || "Không thể đóng bình chọn.");
            }
        });
        footer.append(close);
    }
    card.append(footer);
}

function openPollModal() {
    if (!currentRoom) return alert("Vui lòng chọn một cuộc trò chuyện trước.");
    pollModal?.classList.remove("hidden");
    pollQuestionInput?.focus();
}

function closePollModal() {
    pollModal?.classList.add("hidden");
    pollForm?.reset();
    if (pollOptionsInputs) {
        pollOptionsInputs.querySelectorAll(".poll-option-input").forEach((input, index) => {
            if (index >= 2) input.remove();
        });
    }
}

if (pollOpenButton) pollOpenButton.addEventListener("click", openPollModal);
if (pollCancelButton) pollCancelButton.addEventListener("click", closePollModal);
if (pollModal) {
    pollModal.addEventListener("click", (event) => {
        if (event.target === pollModal) closePollModal();
    });
}
if (pollAddOptionButton && pollOptionsInputs) {
    pollAddOptionButton.addEventListener("click", () => {
        const count = pollOptionsInputs.querySelectorAll(".poll-option-input").length;
        if (count >= 6) return alert("Bình chọn tối đa 6 lựa chọn.");
        const input = document.createElement("input");
        input.type = "text";
        input.className = "poll-option-input";
        input.maxLength = 80;
        input.placeholder = `Lựa chọn ${count + 1}`;
        input.required = true;
        pollOptionsInputs.append(input);
        input.focus();
    });
}
if (pollForm) {
    pollForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const room = currentRoom;
        const question = pollQuestionInput.value.trim();
        const options = [...pollOptionsInputs.querySelectorAll(".poll-option-input")]
            .map((input) => input.value.trim()).filter(Boolean);
        if (!question || options.length < 2) return alert("Cần câu hỏi và ít nhất 2 lựa chọn.");
        try {
            await apiFetch(`/messages/${encodeURIComponent(room)}/polls`, {
                method: "POST",
                body: JSON.stringify({ question, options }),
            });
            closePollModal();
            showToast("Đã đăng bình chọn.", "info");
        } catch (error) {
            alert(error.message || "Không thể tạo bình chọn.");
        }
    });
}

function openForwardModal(message) {
    forwardingMessage = message;
    if (!forwardModal || !forwardTargets) return;
    forwardTargets.replaceChildren();
    const targets = [];
    if (currentRoom !== GOLD_ROOM_ID) {
        targets.push({ room: GOLD_ROOM_ID, label: "📈 Tín hiệu giá vàng", detail: "Phòng cộng đồng" });
    }
    for (const group of groups) {
        if (group.id !== currentRoom) {
            targets.push({ room: group.id, label: `👥 ${group.name}`, detail: `${group.members.length} thành viên` });
        }
    }
    for (const user of users) {
        const room = getPrivateRoomId(currentUsername, user.username);
        if (room !== currentRoom) {
            targets.push({ room, label: user.username, detail: "Trò chuyện riêng" });
        }
    }
    if (!targets.length) {
        const empty = document.createElement("p");
        empty.className = "forward-empty";
        empty.textContent = "Chưa có cuộc trò chuyện đích nào khác.";
        forwardTargets.append(empty);
    }
    for (const target of targets) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "forward-target";
        const label = document.createElement("strong");
        label.textContent = target.label;
        const detail = document.createElement("small");
        detail.textContent = target.detail;
        button.append(label, detail);
        button.addEventListener("click", async () => {
            try {
                await apiFetch(`/messages/${encodeURIComponent(currentRoom)}/forward`, {
                    method: "POST",
                    body: JSON.stringify({ message_id: forwardingMessage._id, target_room: target.room }),
                });
                forwardModal.classList.add("hidden");
                forwardingMessage = null;
                showToast(`Đã chuyển tiếp tới ${target.label}.`, "info");
            } catch (error) {
                alert(error.message || "Không thể chuyển tiếp tin nhắn.");
            }
        });
        forwardTargets.append(button);
    }
    forwardModal.classList.remove("hidden");
}

if (forwardCancelButton) {
    forwardCancelButton.addEventListener("click", () => {
        forwardModal?.classList.add("hidden");
        forwardingMessage = null;
    });
}
if (forwardModal) {
    forwardModal.addEventListener("click", (event) => {
        if (event.target === forwardModal) {
            forwardModal.classList.add("hidden");
            forwardingMessage = null;
        }
    });
}

function mentionCandidates() {
    const names = new Set();
    const group = groups.find((item) => item.id === currentRoom);
    if (group) group.members.forEach((name) => names.add(name));
    users.forEach((user) => names.add(user.username));
    names.delete(currentUsername);
    return [...names].sort();
}

function updateMentionPicker() {
    if (!mentionPicker || !messageInput) return;
    const caret = messageInput.selectionStart ?? messageInput.value.length;
    const before = messageInput.value.slice(0, caret);
    const match = before.match(/(?:^|\s)@([A-Za-z0-9_.-]*)$/);
    if (!match || !currentRoom) {
        mentionPicker.classList.add("hidden");
        return;
    }
    const query = match[1].toLocaleLowerCase();
    const candidates = mentionCandidates()
        .filter((name) => name.toLocaleLowerCase().includes(query))
        .slice(0, 6);
    if (!candidates.length) {
        mentionPicker.classList.add("hidden");
        return;
    }
    mentionPicker.replaceChildren();
    for (const name of candidates) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "mention-option";
        button.setAttribute("role", "option");
        button.textContent = `@${name}`;
        button.addEventListener("click", () => {
            const start = caret - match[1].length - 1;
            messageInput.value = `${messageInput.value.slice(0, start)}@${name} ${messageInput.value.slice(caret)}`;
            const nextCaret = start + name.length + 2;
            messageInput.focus();
            messageInput.setSelectionRange(nextCaret, nextCaret);
            mentionPicker.classList.add("hidden");
        });
        mentionPicker.append(button);
    }
    mentionPicker.classList.remove("hidden");
}

if (messageInput) {
    messageInput.addEventListener("input", updateMentionPicker);
    messageInput.addEventListener("blur", () => {
        window.setTimeout(() => mentionPicker?.classList.add("hidden"), 150);
    });
}

if (sendBtn) sendBtn.addEventListener("click", sendMessage);
if (messageInput) {
    messageInput.addEventListener("input", noteComposerTyping);
    messageInput.addEventListener("blur", stopComposerTyping);
    messageInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            stopComposerTyping();
            sendMessage();
        }
    });
}

const chatEmojis = [
    "😀", "😃", "😄", "😁", "😆", "😅", "😂", "🤣",
    "😊", "😇", "🙂", "🙃", "😉", "😍", "🥰", "😘",
    "😋", "😜", "🤔", "🤗", "🥳", "😭", "😢", "😡",
    "👍", "👎", "👏", "🙌", "🙏", "❤️", "💖", "💕",
    "💯", "🔥", "✨", "🎉", "🎂", "🌹", "🐱", "🐶",
];
let emojiSelectionStart = messageInput?.selectionStart || 0;
let emojiSelectionEnd = messageInput?.selectionEnd || 0;

if (emojiPicker && emojiPickerButton) {
    for (const emoji of chatEmojis) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = emoji;
        button.setAttribute("aria-label", emoji);
        button.title = emoji;
        button.addEventListener("pointerdown", (event) => event.preventDefault());
        button.addEventListener("click", () => {
            if (!messageInput) return;
            messageInput.focus();
            const start = Math.min(emojiSelectionStart, messageInput.value.length);
            const end = Math.min(Math.max(emojiSelectionEnd, start), messageInput.value.length);
            messageInput.setRangeText(emoji, start, end, "end");
            emojiSelectionStart = emojiSelectionEnd = start + emoji.length;
            emojiPicker.classList.add("hidden");
            emojiPickerButton.setAttribute("aria-expanded", "false");
        });
        emojiPicker.append(button);
    }

    emojiPickerButton.addEventListener("click", () => {
        if (messageInput) {
            emojiSelectionStart = messageInput.selectionStart;
            emojiSelectionEnd = messageInput.selectionEnd;
        }
        const isOpening = emojiPicker.classList.contains("hidden");
        emojiPicker.classList.toggle("hidden", !isOpening);
        emojiPickerButton.setAttribute("aria-expanded", String(isOpening));
    });

    document.addEventListener("pointerdown", (event) => {
        if (!emojiPicker.contains(event.target) && !emojiPickerButton.contains(event.target)) {
            emojiPicker.classList.add("hidden");
            emojiPickerButton.setAttribute("aria-expanded", "false");
        }
    });

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !emojiPicker.classList.contains("hidden")) {
            emojiPicker.classList.add("hidden");
            emojiPickerButton.setAttribute("aria-expanded", "false");
            emojiPickerButton.focus();
        }
    });
}

const fileInput = document.getElementById("file-input");
const voiceRecordButton = document.getElementById("voice-record-btn");

function getSupportedAudioMimeType() {
    if (!window.MediaRecorder) return "";
    const preferredMimeTypes = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/mp4",
        "audio/ogg;codecs=opus",
        "audio/ogg",
        "audio/mpeg",
    ];
    return preferredMimeTypes.find((mimeType) => MediaRecorder.isTypeSupported(mimeType)) || "";
}

let voiceRecorder = null;
let voiceRecorderStream = null;
let voiceRecorderChunks = [];
let voiceRecordingRoom = "";
let voiceRecordingSocket = null;
let isVoiceRecording = false;

async function sendChatFile(file, expectedRoom = currentRoom, expectedSocket = socket) {
    if (!currentRoom) {
        alert("Vui lòng chọn người cần nhắn trước khi đính kèm tệp.");
        return false;
    }
    if (currentRoom !== expectedRoom) {
        alert("Bạn đã đổi cuộc trò chuyện; tệp chưa được gửi.");
        return false;
    }
    if (file.size > 20 * 1024 * 1024) {
        alert("Tệp vượt quá giới hạn 20 MB.");
        return false;
    }
    if (socket !== expectedSocket || expectedSocket?.readyState !== WebSocket.OPEN) {
        alert("Đang kết nối lại. Vui lòng thử gửi lại.");
        return false;
    }

    const formData = new FormData();
    formData.append("file", file);

    try {
        const data = await apiFetch("/upload", {
            method: "POST",
            body: formData
        });
        if (expectedRoom !== currentRoom || expectedSocket !== socket || expectedSocket.readyState !== WebSocket.OPEN) {
            throw new Error("Bạn đã chuyển cuộc trò chuyện hoặc bị mất kết nối; tệp chưa được gửi.");
        }
        expectedSocket.send(JSON.stringify({
            type: "chat",
            content: data.url,
            ...(pendingReply ? { reply_to: pendingReply.id } : {}),
        }));
        clearPendingReply();
        return true;
    } catch (error) {
        alert("Lỗi gửi tệp: " + error.message);
        return false;
    }
}

if (fileInput) {
    fileInput.addEventListener("change", async function (e) {
        const file = e.target.files[0];
        if (!file) return;
        await sendChatFile(file);
        fileInput.value = "";
    });
}

async function startVoiceRecording() {
    if (!currentRoom) return alert("Vui lòng chọn một cuộc trò chuyện trước khi ghi thoại.");
    if (!window.isSecureContext) {
        return alert("Trình duyệt chặn microphone trên kết nối HTTP. Hãy mở ứng dụng bằng HTTPS để ghi âm trên điện thoại.");
    }
    if (!navigator.mediaDevices?.getUserMedia) {
        return alert("Trình duyệt này không hỗ trợ ghi âm thoại. Hãy thử bằng trình duyệt mới hơn.");
    }
    if (!window.MediaRecorder) {
        return alert("Trình duyệt không hỗ trợ ghi âm cho tin nhắn thoại.");
    }

    const requestedRoom = currentRoom;
    const requestedSocket = socket;
    try {
        voiceRecorderStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const mimeType = getSupportedAudioMimeType();
        voiceRecorder = new MediaRecorder(voiceRecorderStream, mimeType ? { mimeType } : undefined);
        voiceRecorderChunks = [];
        voiceRecorderRoom = requestedRoom;
        voiceRecordingSocket = requestedSocket;
        isVoiceRecording = true;
        if (voiceRecordButton) {
            voiceRecordButton.textContent = "⏹️";
            voiceRecordButton.title = "Dừng ghi tin nhắn thoại";
            voiceRecordButton.setAttribute("aria-label", "Dừng ghi tin nhắn thoại");
        }

        voiceRecorder.ondataavailable = (event) => {
            if (event.data?.size) voiceRecorderChunks.push(event.data);
        };

        voiceRecorder.onstop = async () => {
            const stream = voiceRecorderStream;
            voiceRecorderStream = null;
            voiceRecorder = null;
            if (stream) stream.getTracks().forEach((track) => track.stop());
            if (!voiceRecorderChunks.length) {
                isVoiceRecording = false;
                if (voiceRecordButton) {
                    voiceRecordButton.textContent = "🎙️";
                    voiceRecordButton.title = "Ghi tin nhắn thoại";
                    voiceRecordButton.setAttribute("aria-label", "Ghi tin nhắn thoại");
                }
                return;
            }
            const mimeType = voiceRecorderChunks[0]?.type || getSupportedAudioMimeType() || "audio/webm";
            const audioBlob = new Blob(voiceRecorderChunks, { type: mimeType });
            const audioFile = new File([
                audioBlob,
            ], `voice-${Date.now()}.${mimeType.includes("mp4") ? "m4a" : mimeType.includes("mpeg") ? "mp3" : mimeType.includes("ogg") ? "ogg" : mimeType.includes("wav") ? "wav" : "webm"}`, {
                type: mimeType,
            });
            isVoiceRecording = false;
            if (voiceRecordButton) {
                voiceRecordButton.textContent = "🎙️";
                voiceRecordButton.title = "Ghi tin nhắn thoại";
                voiceRecordButton.setAttribute("aria-label", "Ghi tin nhắn thoại");
            }
            await sendChatFile(audioFile, voiceRecorderRoom, voiceRecordingSocket);
            voiceRecorderRoom = "";
            voiceRecordingSocket = null;
        };

        voiceRecorder.start();
    } catch (error) {
        voiceRecorderStream?.getTracks().forEach((track) => track.stop());
        voiceRecorderStream = null;
        voiceRecorder = null;
        isVoiceRecording = false;
        if (voiceRecordButton) {
            voiceRecordButton.textContent = "🎙️";
            voiceRecordButton.title = "Ghi tin nhắn thoại";
            voiceRecordButton.setAttribute("aria-label", "Ghi tin nhắn thoại");
        }
        alert(error.message || "Không thể truy cập microphone để ghi tin nhắn thoại.");
    }
}

function stopVoiceRecording() {
    if (!voiceRecorder || !isVoiceRecording) return;
    voiceRecorder.stop();
}

if (voiceRecordButton) {
    voiceRecordButton.addEventListener("click", () => {
        if (isVoiceRecording) {
            stopVoiceRecording();
            return;
        }
        startVoiceRecording();
    });
}

let cameraStream = null;
let cameraAudioStream = null;
let capturedPhoto = null;
let recordedVideo = null;
let recordedVideoUrl = "";
let mediaRecorder = null;
let recordedVideoChunks = [];
let cameraRoom = "";
let cameraSocket = null;
const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

function stopCamera() {
    cameraStream?.getTracks().forEach((track) => track.stop());
    cameraAudioStream?.getTracks().forEach((track) => track.stop());
    cameraStream = null;
    cameraAudioStream = null;
    if (cameraPreview) cameraPreview.srcObject = null;
}

function closeCamera() {
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
        mediaRecorder.onstop = null;
        mediaRecorder.stop();
    }
    mediaRecorder = null;
    stopCamera();
    capturedPhoto = null;
    recordedVideo = null;
    recordedVideoChunks = [];
    if (recordedVideoUrl) URL.revokeObjectURL(recordedVideoUrl);
    recordedVideoUrl = "";
    if (recordedVideoPreview) {
        recordedVideoPreview.pause();
        recordedVideoPreview.removeAttribute("src");
        recordedVideoPreview.load();
    }
    cameraCanvas?.getContext("2d")?.clearRect(0, 0, cameraCanvas.width, cameraCanvas.height);
    cameraModal?.classList.add("hidden");
    cameraPreview?.classList.remove("hidden");
    recordedVideoPreview?.classList.add("hidden");
    cameraCanvas?.classList.add("hidden");
    capturePhotoButton?.classList.remove("hidden");
    startVideoRecordingButton?.classList.remove("hidden");
    stopVideoRecordingButton?.classList.add("hidden");
    retakePhotoButton?.classList.add("hidden");
    sendPhotoButton?.classList.add("hidden");
    sendRecordedVideoButton?.classList.add("hidden");
    if (cameraRecordingStatus) cameraRecordingStatus.textContent = "";
    cameraRoom = "";
    cameraSocket = null;
}

if (openCameraButton) {
    openCameraButton.addEventListener("click", async () => {
        if (!currentRoom) return alert("Vui lòng chọn một cuộc trò chuyện trước khi chụp ảnh.");
        if (!navigator.mediaDevices?.getUserMedia) {
            return alert("Trình duyệt không hỗ trợ camera hoặc trang chưa được mở qua HTTPS.");
        }
        const requestedRoom = currentRoom;
        const requestedSocket = socket;
        openCameraButton.disabled = true;
        try {
            cameraStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
            cameraPreview.srcObject = cameraStream;
            await cameraPreview.play();
            if (requestedRoom !== currentRoom || requestedSocket !== socket) {
                stopCamera();
                return alert("Cuộc trò chuyện đã thay đổi; camera chưa được mở.");
            }
            cameraRoom = requestedRoom;
            cameraSocket = requestedSocket;
            cameraCanvas.classList.add("hidden");
            cameraPreview.classList.remove("hidden");
            recordedVideoPreview.classList.add("hidden");
            capturePhotoButton.classList.remove("hidden");
            startVideoRecordingButton.classList.remove("hidden");
            stopVideoRecordingButton.classList.add("hidden");
            retakePhotoButton.classList.add("hidden");
            sendPhotoButton.classList.add("hidden");
            sendRecordedVideoButton.classList.add("hidden");
            cameraRecordingStatus.textContent = "";
            cameraModal.classList.remove("hidden");
        } catch (error) {
            stopCamera();
            alert("Không thể mở camera. Hãy kiểm tra quyền truy cập camera và thử lại.");
        } finally {
            openCameraButton.disabled = false;
        }
    });
}

if (capturePhotoButton) {
    capturePhotoButton.addEventListener("click", () => {
        if (!cameraPreview.videoWidth || !cameraPreview.videoHeight) {
            return alert("Camera chưa sẵn sàng. Vui lòng thử lại.");
        }
        cameraCanvas.width = cameraPreview.videoWidth;
        cameraCanvas.height = cameraPreview.videoHeight;
        const context = cameraCanvas.getContext("2d");
        if (!context) return alert("Không thể chụp ảnh trên trình duyệt này.");
        context.drawImage(cameraPreview, 0, 0, cameraCanvas.width, cameraCanvas.height);
        cameraCanvas.toBlob((blob) => {
            if (!blob) return alert("Không thể tạo ảnh chụp. Vui lòng thử lại.");
            capturedPhoto = new File([blob], `photo-${Date.now()}.jpg`, { type: "image/jpeg" });
            stopCamera();
            cameraPreview.classList.add("hidden");
            cameraCanvas.classList.remove("hidden");
            recordedVideoPreview.classList.add("hidden");
            capturePhotoButton.classList.add("hidden");
            startVideoRecordingButton.classList.add("hidden");
            retakePhotoButton.classList.remove("hidden");
            sendPhotoButton.classList.remove("hidden");
        }, "image/jpeg", 0.9);
    });
}

if (retakePhotoButton) {
    retakePhotoButton.addEventListener("click", async () => {
        retakePhotoButton.disabled = true;
        try {
            cameraStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
            cameraPreview.srcObject = cameraStream;
            await cameraPreview.play();
            capturedPhoto = null;
            cameraCanvas.classList.add("hidden");
            cameraPreview.classList.remove("hidden");
            recordedVideoPreview.classList.add("hidden");
            retakePhotoButton.classList.add("hidden");
            sendPhotoButton.classList.add("hidden");
            capturePhotoButton.classList.remove("hidden");
            startVideoRecordingButton.classList.remove("hidden");
            cameraRecordingStatus.textContent = "";
        } catch (error) {
            stopCamera();
            alert("Không thể mở lại camera. Hãy kiểm tra quyền truy cập camera và thử lại.");
        } finally {
            retakePhotoButton.disabled = false;
        }
    });
}

if (startVideoRecordingButton) {
    startVideoRecordingButton.addEventListener("click", async () => {
        if (!cameraStream?.getVideoTracks().length) {
            return alert("Camera chưa sẵn sàng. Vui lòng đóng và mở lại camera.");
        }
        if (!window.MediaRecorder) {
            return alert("Trình duyệt không hỗ trợ quay video.");
        }
        const mimeType = typeof MediaRecorder.isTypeSupported === "function"
            ? ["video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
                .find((type) => MediaRecorder.isTypeSupported(type))
            : "";
        if (!mimeType) return alert("Trình duyệt không hỗ trợ định dạng video được máy chủ chấp nhận.");

        startVideoRecordingButton.disabled = true;
        try {
            cameraAudioStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
            if (!cameraModal || cameraModal.classList.contains("hidden") || !cameraStream) {
                stopCamera();
                return;
            }
            const recordingStream = new MediaStream([
                ...cameraStream.getVideoTracks(),
                ...cameraAudioStream.getAudioTracks(),
            ]);
            recordedVideoChunks = [];
            recordedVideo = null;
            let exceededLimit = false;
            mediaRecorder = new MediaRecorder(recordingStream, { mimeType });
            mediaRecorder.ondataavailable = (event) => {
                if (!event.data.size) return;
                const totalSize = recordedVideoChunks.reduce((total, chunk) => total + chunk.size, 0) + event.data.size;
                if (totalSize > MAX_UPLOAD_BYTES) {
                    exceededLimit = true;
                    if (mediaRecorder?.state === "recording") mediaRecorder.stop();
                    return;
                }
                recordedVideoChunks.push(event.data);
            };
            mediaRecorder.onstop = () => {
                cameraAudioStream?.getTracks().forEach((track) => track.stop());
                cameraAudioStream = null;
                startVideoRecordingButton.classList.remove("hidden");
                startVideoRecordingButton.disabled = false;
                stopVideoRecordingButton.classList.add("hidden");
                if (exceededLimit) {
                    recordedVideoChunks = [];
                    capturePhotoButton.classList.remove("hidden");
                    cameraRecordingStatus.textContent = "Video vượt quá giới hạn 20 MB.";
                    alert("Video đã vượt quá giới hạn 20 MB. Vui lòng quay clip ngắn hơn.");
                    mediaRecorder = null;
                    return;
                }
                const videoBlob = new Blob(recordedVideoChunks, { type: mimeType });
                recordedVideoChunks = [];
                if (!videoBlob.size) {
                    capturePhotoButton.classList.remove("hidden");
                    cameraRecordingStatus.textContent = "Không tạo được video. Vui lòng thử lại.";
                    alert("Không tạo được video. Vui lòng thử quay lại.");
                    mediaRecorder = null;
                    return;
                }
                recordedVideo = new File(
                    [videoBlob],
                    `video-${Date.now()}.${mimeType.startsWith("video/mp4") ? "mp4" : "webm"}`,
                    { type: mimeType.startsWith("video/mp4") ? "video/mp4" : "video/webm" },
                );
                recordedVideoUrl = URL.createObjectURL(recordedVideo);
                recordedVideoPreview.src = recordedVideoUrl;
                cameraPreview.classList.add("hidden");
                cameraCanvas.classList.add("hidden");
                recordedVideoPreview.classList.remove("hidden");
                capturePhotoButton.classList.add("hidden");
                startVideoRecordingButton.classList.add("hidden");
                retakePhotoButton.classList.remove("hidden");
                sendRecordedVideoButton.classList.remove("hidden");
                cameraRecordingStatus.textContent = `Đã quay ${(recordedVideo.size / (1024 * 1024)).toFixed(1)} MB.`;
                mediaRecorder = null;
            };
            mediaRecorder.start(1000);
            capturePhotoButton.classList.add("hidden");
            startVideoRecordingButton.classList.add("hidden");
            stopVideoRecordingButton.classList.remove("hidden");
            cameraRecordingStatus.textContent = "Đang quay video có âm thanh (tối đa 20 MB)...";
        } catch (error) {
            cameraAudioStream?.getTracks().forEach((track) => track.stop());
            cameraAudioStream = null;
            mediaRecorder = null;
            capturePhotoButton.classList.remove("hidden");
            startVideoRecordingButton.classList.remove("hidden");
            stopVideoRecordingButton.classList.add("hidden");
            cameraRecordingStatus.textContent = "";
            alert("Không thể bắt đầu quay video. Hãy kiểm tra quyền truy cập micro và thử lại.");
        } finally {
            startVideoRecordingButton.disabled = false;
        }
    });
}

if (stopVideoRecordingButton) {
    stopVideoRecordingButton.addEventListener("click", () => {
        if (mediaRecorder?.state === "recording") {
            stopVideoRecordingButton.disabled = true;
            cameraRecordingStatus.textContent = "Đang xử lý video...";
            mediaRecorder.stop();
            stopVideoRecordingButton.disabled = false;
        }
    });
}

if (sendRecordedVideoButton) {
    sendRecordedVideoButton.addEventListener("click", async () => {
        if (!recordedVideo) return;
        sendRecordedVideoButton.disabled = true;
        const sent = await sendChatFile(recordedVideo, cameraRoom, cameraSocket);
        sendRecordedVideoButton.disabled = false;
        if (sent) closeCamera();
    });
}

if (sendPhotoButton) {
    sendPhotoButton.addEventListener("click", async () => {
        if (!capturedPhoto) return;
        sendPhotoButton.disabled = true;
        const sent = await sendChatFile(capturedPhoto, cameraRoom, cameraSocket);
        sendPhotoButton.disabled = false;
        if (sent) closeCamera();
    });
}

if (closeCameraButton) closeCameraButton.addEventListener("click", closeCamera);
if (cameraModal) {
    cameraModal.addEventListener("click", (event) => {
        if (event.target === cameraModal) closeCamera();
    });
}
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && cameraModal && !cameraModal.classList.contains("hidden")) closeCamera();
});

const logoutConfirmModal = document.getElementById("logout-confirm-modal");
const logoutConfirmBtn = document.getElementById("logout-confirm-btn");
const logoutCancelBtn = document.getElementById("logout-cancel-btn");
const accountMenu = document.getElementById("account-menu");

function closeAccountMenu() {
    accountMenu?.classList.add("hidden");
    appRailAvatarButton?.setAttribute("aria-expanded", "false");
}

function openLogoutConfirm() {
    closeAccountMenu();
    profileModal?.classList.add("hidden");
    logoutConfirmModal?.classList.remove("hidden");
    setTimeout(() => logoutCancelBtn?.focus(), 40);
}

function closeLogoutConfirm() {
    logoutConfirmModal?.classList.add("hidden");
}

if (logoutBtn) logoutBtn.addEventListener("click", openLogoutConfirm);
logoutCancelBtn?.addEventListener("click", closeLogoutConfirm);
logoutConfirmBtn?.addEventListener("click", () => {
    closeLogoutConfirm();
    signOut();
});
logoutConfirmModal?.addEventListener("click", (event) => {
    if (event.target === logoutConfirmModal) closeLogoutConfirm();
});
document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (logoutConfirmModal && !logoutConfirmModal.classList.contains("hidden")) {
        closeLogoutConfirm();
    } else {
        closeAccountMenu();
    }
});
document.addEventListener("click", (event) => {
    if (!accountMenu || accountMenu.classList.contains("hidden")) return;
    if (!accountMenu.contains(event.target) && !appRailAvatarButton?.contains(event.target)) {
        closeAccountMenu();
    }
});
document.getElementById("account-menu-profile-btn")?.addEventListener("click", () => {
    closeAccountMenu();
    openProfilePage(currentUsername);
});
document.getElementById("account-menu-settings-btn")?.addEventListener("click", () => {
    closeAccountMenu();
    document.getElementById("my-profile-modal-btn")?.click();
});
document.getElementById("account-menu-logout-btn")?.addEventListener("click", openLogoutConfirm);
if (userSearch) userSearch.addEventListener("input", renderUsersList);
if (userSearch) userSearch.addEventListener("input", renderGroupsList);
document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && currentRoom) markChatRead(currentRoom);
});

const backUsersBtn = document.getElementById("back-users-btn");
if (backUsersBtn) {
    backUsersBtn.addEventListener("click", () => {
        if (chatLayout) chatLayout.classList.remove("mobile-chat-open");
    });
}

function createFriendItem(user, actions = [], onSelect = null) {
    const item = document.createElement("article");
    item.className = "friend-item";
    const avatar = document.createElement("img");
    avatar.className = "tg-avatar";
    avatar.alt = "";
    setAvatarImage(avatar, user.avatar_url);
    const identity = document.createElement("div");
    identity.className = "friend-item-identity";
    const name = document.createElement("strong");
    name.textContent = user.username;
    const bio = document.createElement("span");
    bio.textContent = user.bio || "Thành viên KaratChat";
    identity.append(name, bio);
    if (onSelect) {
        const openButton = document.createElement("button");
        openButton.type = "button";
        openButton.className = "friend-item-open";
        openButton.setAttribute("aria-label", `Mở trò chuyện với ${user.username}`);
        openButton.append(avatar, identity);
        openButton.addEventListener("click", onSelect);
        item.append(openButton);
    } else {
        item.append(avatar, identity);
    }
    for (const action of actions) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = action.className || "friend-item-action";
        button.textContent = action.label;
        button.addEventListener("click", () => action.onClick(button));
        item.append(button);
    }
    return item;
}

function showFriendListMessage(container, message) {
    if (!container) return;
    const empty = document.createElement("p");
    empty.className = "friend-list-empty";
    empty.textContent = message;
    container.replaceChildren(empty);
}

async function loadFriendLists() {
    if (!friendRequestsList || !friendsList) return;
    friendRequestsList.setAttribute("aria-busy", "true");
    friendsList.setAttribute("aria-busy", "true");
    try {
        const [requests, friends, contacts] = await Promise.all([
            apiFetch("/friend-requests"),
            apiFetch("/friends"),
            apiFetch("/contacts"),
        ]);
        updateFriendBadge(requests.length);
        loadFriendSuggestions();
        friendRequestsList.replaceChildren();
        if (!requests.length) showFriendListMessage(friendRequestsList, "Chưa có lời mời kết bạn.");
        for (const request of requests) {
            const accept = {
                label: "Chấp nhận",
                className: "friend-item-action primary",
                onClick: async () => {
                    try {
                        await apiFetch(`/friend-requests/${encodeURIComponent(request.id)}/accept`, { method: "POST" });
                        await loadFriendLists();
                    } catch (error) {
                        alert(error.message || "Không thể chấp nhận lời mời.");
                    }
                },
            };
            const decline = {
                label: "Từ chối",
                onClick: async () => {
                    try {
                        await apiFetch(`/friend-requests/${encodeURIComponent(request.id)}`, { method: "DELETE" });
                        await loadFriendLists();
                    } catch (error) {
                        alert(error.message || "Không thể từ chối lời mời.");
                    }
                },
            };
            friendRequestsList.append(createFriendItem(request, [accept, decline]));
        }

        const directory = new Map();
        for (const contact of contacts) directory.set(contact.username, contact);
        for (const friend of friends) directory.set(friend.username, friend);
        friendsList.replaceChildren();
        if (!directory.size) showFriendListMessage(friendsList, "Danh bạ trống. Hãy tìm bạn bằng số điện thoại.");
        for (const friend of directory.values()) {
            const chat = {
                label: "Mở trò chuyện",
                className: "friend-item-action primary",
                onClick: () => {
                    contactsModal?.classList.add("hidden");
                    switchPrivateChat(friend.username, friend.avatar_url);
                },
            };
            friendsList.append(createFriendItem(friend, [chat]));
        }
    } catch (error) {
        showFriendListMessage(friendRequestsList, error.message || "Không thể tải danh sách bạn bè.");
        showFriendListMessage(friendsList, "Hãy thử tải lại danh sách.");
    } finally {
        friendRequestsList.removeAttribute("aria-busy");
        friendsList.removeAttribute("aria-busy");
    }
}

function setContactsView(view) {
    const showDirectory = view !== "search";
    friendsDirectoryView?.classList.toggle("hidden", !showDirectory);
    friendsSearchView?.classList.toggle("hidden", showDirectory);
    contactsDirectoryTab?.classList.toggle("active", showDirectory);
    contactsDirectoryTab?.setAttribute("aria-selected", String(showDirectory));
    contactsSearchTab?.classList.toggle("active", !showDirectory);
    contactsSearchTab?.setAttribute("aria-selected", String(!showDirectory));
}

contactsDirectoryTab?.addEventListener("click", () => setContactsView("friends"));
contactsSearchTab?.addEventListener("click", () => setContactsView("search"));

async function openContactsModal(view = "friends") {
    if (!contactsModal) return;
    contactsModal.classList.remove("hidden");
    setContactsView(view);
    if (view === "search" && friendSearchStatus) friendSearchStatus.textContent = "";
    if (view === "search" && friendSearchResult) {
        friendSearchResult.replaceChildren();
        friendSearchResult.classList.add("hidden");
    }
    await loadFriendLists();
}

document.getElementById("contacts-close-btn")?.addEventListener("click", () => {
    contactsModal?.classList.add("hidden");
});
contactsModal?.addEventListener("click", (event) => {
    if (event.target === contactsModal) contactsModal.classList.add("hidden");
});
friendSearchForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const phone = friendPhoneSearch?.value.trim();
    if (!phone || !friendSearchStatus || !friendSearchResult) return;
    friendSearchStatus.textContent = "Đang tìm...";
    friendSearchResult.replaceChildren();
    friendSearchResult.classList.add("hidden");
    try {
        const user = await apiFetch(`/friends/search?phone=${encodeURIComponent(phone)}`);
        const openChat = () => {
            contactsModal?.classList.add("hidden");
            switchPrivateChat(user.username, user.avatar_url);
        };
        const chatAction = {
            label: "Mở trò chuyện",
            className: "friend-item-action primary",
            onClick: openChat,
        };
        const addAction = {
            label: "Kết bạn",
            className: "friend-item-action primary",
            onClick: async (addButton) => {
                addButton.disabled = true;
                try {
                    await apiFetch("/friend-requests", {
                        method: "POST",
                        body: JSON.stringify({ phone }),
                    });
                    addButton.textContent = "Đã gửi lời mời";
                    if (friendSearchStatus) friendSearchStatus.textContent = "Đã gửi lời mời kết bạn.";
                } catch (error) {
                    addButton.disabled = false;
                    alert(error.message || "Không thể gửi lời mời kết bạn.");
                }
            },
        };
        friendSearchResult.append(createFriendItem(user, [chatAction, addAction], openChat));
        friendSearchResult.classList.remove("hidden");
        friendSearchStatus.textContent = "Đã tìm thấy và lưu vào danh bạ.";
        await loadFriendLists();
    } catch (error) {
        friendSearchStatus.textContent = error.message || "Không tìm thấy tài khoản.";
    }
});

const myProfileBtn = document.getElementById("my-profile-modal-btn");
let profileAvatarObjectUrl = "";

function setProfileAvatarPreview(source) {
    if (!profileAvatarPreview) return;
    if (profileAvatarObjectUrl) {
        URL.revokeObjectURL(profileAvatarObjectUrl);
        profileAvatarObjectUrl = "";
    }
    setAvatarImage(profileAvatarPreview, source);
}

async function openMyProfile() {
    try {
        const user = await apiFetch(`/profile/${encodeURIComponent(currentUsername)}`);
        if (profileUsername) profileUsername.textContent = user.username;
        if (profilePhoneInput) profilePhoneInput.value = user.phone || "";
        if (profileAvatarInput) profileAvatarInput.value = user.avatar_url || "";
        if (profileAvatarFile) profileAvatarFile.value = "";
        if (profileAvatarFileName) profileAvatarFileName.textContent = "JPG, PNG, GIF hoặc WebP";
        setProfileAvatarPreview(user.avatar_url || DEFAULT_AVATAR);
        if (profileBioInput) profileBioInput.value = user.bio || "";
        if (profileModal) profileModal.classList.remove("hidden");
    } catch (error) {
        alert(error.message || "Không thể tải hồ sơ.");
    }
}

myProfileBtn?.addEventListener("click", openMyProfile);
appRailAvatarButton?.addEventListener("click", (event) => {
    event.stopPropagation();
    const menu = document.getElementById("account-menu");
    if (!menu) {
        openProfilePage(currentUsername);
        return;
    }
    const willOpen = menu.classList.contains("hidden");
    menu.classList.toggle("hidden", !willOpen);
    appRailAvatarButton.setAttribute("aria-expanded", String(willOpen));
});

if (profileAvatarFile) {
    profileAvatarFile.addEventListener("change", () => {
        const file = profileAvatarFile.files?.[0];
        if (!file) return;
        if (!["image/jpeg", "image/png", "image/gif", "image/webp"].includes(file.type)) {
            alert("Chọn ảnh JPG, PNG, GIF hoặc WebP.");
            profileAvatarFile.value = "";
            return;
        }
        if (file.size > 20 * 1024 * 1024) {
            alert("Ảnh đại diện không được lớn hơn 20 MB.");
            profileAvatarFile.value = "";
            return;
        }
        if (profileAvatarObjectUrl) URL.revokeObjectURL(profileAvatarObjectUrl);
        profileAvatarObjectUrl = URL.createObjectURL(file);
        if (profileAvatarPreview) profileAvatarPreview.src = profileAvatarObjectUrl;
        if (profileAvatarFileName) profileAvatarFileName.textContent = file.name;
    });
}

if (profileAvatarInput) {
    profileAvatarInput.addEventListener("input", () => {
        if (!profileAvatarFile?.files?.length) setProfileAvatarPreview(profileAvatarInput.value.trim());
    });
}

const closeProfileBtn = document.getElementById("close-profile-btn");
if (closeProfileBtn) {
    closeProfileBtn.addEventListener("click", () => {
        if (profileModal) profileModal.classList.add("hidden");
    });
}

if (profileModal) {
    profileModal.addEventListener("click", (event) => {
        if (event.target === profileModal) profileModal.classList.add("hidden");
    });
}

const saveProfileBtn = document.getElementById("save-profile-btn");
if (saveProfileBtn) {
    saveProfileBtn.addEventListener("click", async () => {
        try {
            const selectedAvatar = profileAvatarFile?.files?.[0];
            let avatarUrl = profileAvatarInput.value.trim();
            if (selectedAvatar) {
                const formData = new FormData();
                formData.append("file", selectedAvatar);
                const uploadedAvatar = await apiFetch("/upload", {
                    method: "POST",
                    body: formData,
                });
                avatarUrl = uploadedAvatar.url;
                profileAvatarInput.value = avatarUrl;
                profileAvatarFile.value = "";
                if (profileAvatarFileName) profileAvatarFileName.textContent = "JPG, PNG, GIF hoặc WebP";
                setProfileAvatarPreview(avatarUrl);
            }
            await apiFetch(`/profile/${encodeURIComponent(currentUsername)}`, {
                method: "PUT",
                body: JSON.stringify({
                    avatar_url: avatarUrl,
                    bio: profileBioInput.value.trim(),
                    phone: profilePhoneInput?.value.trim() || "",
                }),
            });
            if (profileModal) profileModal.classList.add("hidden");
            await loadUsersList();
            const myProfile = await apiFetch(`/profile/${encodeURIComponent(currentUsername)}`);
            setAvatarImage(appRailAvatar, myProfile.avatar_url);
            if (currentTargetUser === currentUsername && headerAvatar) {
                setAvatarImage(headerAvatar, myProfile.avatar_url);
            }
            if (currentTargetUser === currentUsername && conversationInfoAvatar) {
                setAvatarImage(conversationInfoAvatar, myProfile.avatar_url);
            }
        } catch (error) {
            alert(error.message || "Không thể lưu hồ sơ.");
        }
    });
}

function parseYouTubeLink(value) {
    let url;
    try {
        url = new URL(value);
    } catch {
        return null;
    }
    const host = url.hostname.toLowerCase();
    const isShortLink = host === "youtu.be";
    const isYouTubeHost = [
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    ].includes(host);
    if (url.protocol !== "https:" || (!isShortLink && !isYouTubeHost)) return null;

    let videoId = "";
    if (isShortLink) {
        videoId = url.pathname.split("/").filter(Boolean)[0] || "";
    } else {
        videoId = url.searchParams.get("v") || "";
        const pathMatch = url.pathname.match(/^\/(?:embed|shorts|live)\/([^/]+)/);
        if (!videoId && pathMatch) videoId = pathMatch[1];
    }
    const playlistId = url.searchParams.get("list") || "";
    if (videoId && !/^[A-Za-z0-9_-]{11}$/.test(videoId)) return null;
    if (playlistId && !/^[A-Za-z0-9_-]{10,100}$/.test(playlistId)) return null;
    if (!videoId && !playlistId) return null;

    const embedUrl = videoId ?
        new URL(`/embed/${encodeURIComponent(videoId)}`, "https://www.youtube-nocookie.com") :
        new URL("/embed/videoseries", "https://www.youtube-nocookie.com");
    embedUrl.searchParams.set("rel", "0");
    if (playlistId) embedUrl.searchParams.set("list", playlistId);
    return {
        embedUrl: embedUrl.href,
        key: `${videoId}:${playlistId}`,
        videoId,
        playlistId,
        defaultName: playlistId && !videoId ? "Playlist YouTube" : `YouTube · ${videoId}`,
    };
}

function musicStorageKey(username) {
    return `chat_youtube_library_${username}`;
}

function legacyMusicStorageKey(username) {
    return `chat_youtube_playlist_${username}`;
}

function getActiveMusicPlaylist() {
    let active = musicLibrary.find((playlist) => playlist.id === activeMusicPlaylistId);
    if (!active) {
        active = musicLibrary[0];
        activeMusicPlaylistId = active?.id || "";
    }
    if (!active) {
        active = { id: "default", name: "Danh sách của tôi", tracks: [] };
        musicLibrary = [active];
        activeMusicPlaylistId = active.id;
    }
    musicPlaylist = active.tracks;
    return active;
}

function normalizeMusicTracks(entries) {
    if (!Array.isArray(entries)) return [];
    return entries.slice(0, 100).flatMap((entry) => {
        if (!entry || typeof entry.sourceUrl !== "string" || typeof entry.name !== "string") return [];
        const parsed = parseYouTubeLink(entry.sourceUrl);
        return parsed ? [{ ...parsed, name: entry.name.slice(0, 100), sourceUrl: entry.sourceUrl }] : [];
    });
}

function normalizeMusicHistory(entries) {
    if (!Array.isArray(entries)) return [];
    return entries.slice(0, 100).flatMap((entry) => {
        if (!entry || typeof entry.sourceUrl !== "string" || typeof entry.name !== "string") return [];
        const parsed = parseYouTubeLink(entry.sourceUrl);
        return parsed ? [{
            ...parsed,
            name: entry.name.slice(0, 100),
            sourceUrl: entry.sourceUrl,
            playedAt: Number.isFinite(entry.playedAt) ? entry.playedAt : 0,
        }] : [];
    });
}

function saveYouTubePlaylist() {
    try {
        getActiveMusicPlaylist();
        localStorage.setItem(musicStorageKey(currentUsername), JSON.stringify({
            version: 2,
            activePlaylistId: activeMusicPlaylistId,
            playlists: musicLibrary.map(({ id, name, tracks }) => ({
                id,
                name,
                tracks: tracks.map(({ name: trackName, sourceUrl }) => ({ name: trackName, sourceUrl })),
            })),
            favorites: musicFavorites.map(({ name, sourceUrl }) => ({ name, sourceUrl })),
            history: musicHistory.slice(0, 100).map(({ name, sourceUrl, playedAt }) => ({
                name,
                sourceUrl,
                playedAt,
            })),
            shuffle: musicShuffle,
            repeatMode: musicRepeatMode,
        }));
        return true;
    } catch (error) {
        if (musicFeedback) {
            musicFeedback.textContent = error.message || "Không thể lưu danh sách link trong trình duyệt.";
            musicFeedback.classList.add("error");
        }
        return false;
    }
}

function getVisibleMusicTracks() {
    if (musicLibraryView === "favorites") return musicFavorites;
    if (musicLibraryView === "history") return musicHistory;
    return getActiveMusicPlaylist().tracks;
}

function updateMusicLibraryControls() {
    if (musicLibrarySelect) {
        musicLibrarySelect.replaceChildren();
        for (const playlist of musicLibrary) {
            const option = document.createElement("option");
            option.value = playlist.id;
            option.textContent = playlist.name;
            option.selected = playlist.id === activeMusicPlaylistId;
            musicLibrarySelect.append(option);
        }
    }
    document.querySelectorAll("[data-music-library-view]").forEach((button) => {
        const active = button.dataset.musicLibraryView === musicLibraryView;
        button.classList.toggle("active", active);
        button.setAttribute("aria-pressed", String(active));
    });
    if (musicShuffleButton) {
        musicShuffleButton.textContent = `🔀 Trộn: ${musicShuffle ? "bật" : "tắt"}`;
        musicShuffleButton.setAttribute("aria-pressed", String(musicShuffle));
    }
    if (musicRepeatButton) {
        const labels = { off: "tắt", all: "tất cả", one: "một bài" };
        musicRepeatButton.textContent = `🔁 Lặp: ${labels[musicRepeatMode] || "tắt"}`;
        musicRepeatButton.setAttribute("aria-label", `Chế độ lặp: ${labels[musicRepeatMode] || "tắt"}`);
    }
}

function addMusicHistory(track) {
    musicHistory = [
        { name: track.name, sourceUrl: track.sourceUrl, playedAt: Date.now() },
        ...musicHistory.filter((item) => item.sourceUrl !== track.sourceUrl),
    ].slice(0, 100);
    saveYouTubePlaylist();
}

function openMusicTrackFromLibrary(track) {
    const active = getActiveMusicPlaylist();
    let index = active.tracks.findIndex((item) => item.key === track.key);
    if (index < 0) {
        if (active.tracks.length >= 100) {
            showToast("Playlist hiện tại đã đạt giới hạn 100 video.", "error");
            return;
        }
        active.tracks.push(track);
        index = active.tracks.length - 1;
        if (!saveYouTubePlaylist()) return;
    }
    musicLibraryView = "playlist";
    renderMusicPlaylist();
    playMusicTrack(index);
}

function addMusicTrackToQueue(track, { prepend = false } = {}) {
    const active = getActiveMusicPlaylist();
    const existingIndex = active.tracks.findIndex((item) => item.key === track.key);
    if (existingIndex >= 0) return existingIndex;
    if (active.tracks.length >= 100) {
        showToast("Playlist hiện tại đã đạt giới hạn 100 video.", "error");
        return -1;
    }
    if (prepend) {
        active.tracks.unshift(track);
        if (currentMusicIndex >= 0) currentMusicIndex++;
    }
    else active.tracks.push(track);
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
    return active.tracks.findIndex((item) => item.key === track.key);
}

function renderMusicPlaylist() {
    if (!musicPlaylistElement) return;
    musicPlaylistElement.replaceChildren();
    getActiveMusicPlaylist();
    updateMusicLibraryControls();
    const tracks = getVisibleMusicTracks();
    const activePlaylist = getActiveMusicPlaylist();
    if (musicTrackCount) {
        musicTrackCount.textContent = musicLibraryView === "favorites" ?
            `${tracks.length} yêu thích` :
            musicLibraryView === "history" ? `${tracks.length} gần đây` :
                `${activePlaylist.tracks.length} bài`;
    }
    if (!tracks.length) {
        const empty = document.createElement("p");
        empty.className = "music-playlist-empty";
        empty.textContent = musicLibraryView === "favorites" ? "Chưa có video yêu thích." :
            musicLibraryView === "history" ? "Lịch sử phát đang trống." :
                "Playlist này chưa có video nào.";
        musicPlaylistElement.append(empty);
        return;
    }
    tracks.forEach((item, visibleIndex) => {
        const queueIndex = activePlaylist.tracks.findIndex((track) => track.key === item.key);
        const card = document.createElement("li");
        card.className = `music-track-row${item.key === currentMusicTrack?.key ? " active" : ""}`;
        card.draggable = musicLibraryView === "playlist";
        card.dataset.index = String(visibleIndex);
        card.addEventListener("dragstart", (event) => {
            if (musicLibraryView !== "playlist") return;
            draggedMusicIndex = visibleIndex;
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", String(visibleIndex));
            card.classList.add("dragging");
        });
        card.addEventListener("dragend", () => card.classList.remove("dragging"));
        card.addEventListener("dragover", (event) => {
            if (musicLibraryView === "playlist") event.preventDefault();
        });
        card.addEventListener("drop", (event) => {
            event.preventDefault();
            const from = Number(event.dataTransfer.getData("text/plain"));
            const to = visibleIndex;
            if (musicLibraryView !== "playlist" || !Number.isInteger(from) || from === to) return;
            reorderMusicTrack(from, to);
        });

        const info = document.createElement("div");
        info.className = "music-track-info";
        const title = document.createElement("h5");
        title.textContent = item.name;
        info.append(title);
        if (musicLibraryView === "history" && item.playedAt) {
            const playedAt = document.createElement("small");
            playedAt.textContent = new Date(item.playedAt).toLocaleString();
            info.append(playedAt);
        }

        const actions = document.createElement("div");
        actions.className = "music-track-actions";
        const playBtn = document.createElement("button");
        playBtn.type = "button";
        playBtn.className = "music-track-select";
        playBtn.textContent = "▶";
        playBtn.setAttribute("aria-label", `Phát ${item.name}`);
        playBtn.addEventListener("click", () => {
            if (musicLibraryView === "playlist" && queueIndex >= 0) playMusicTrack(queueIndex);
            else openMusicTrackFromLibrary(item);
        });

        const favoriteBtn = document.createElement("button");
        favoriteBtn.type = "button";
        const isFavorite = musicFavorites.some((favorite) => favorite.sourceUrl === item.sourceUrl);
        favoriteBtn.textContent = isFavorite ? "♥" : "♡";
        favoriteBtn.title = isFavorite ? "Bỏ yêu thích" : "Thêm vào yêu thích";
        favoriteBtn.setAttribute("aria-label", favoriteBtn.title);
        favoriteBtn.addEventListener("click", () => toggleMusicFavorite(item));

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "music-track-remove";
        removeBtn.textContent = musicLibraryView === "favorites" ? "Bỏ" : "✕";
        removeBtn.setAttribute("aria-label", musicLibraryView === "favorites" ?
            `Bỏ ${item.name} khỏi yêu thích` : `Xóa ${item.name} khỏi playlist`);
        removeBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            if (musicLibraryView === "favorites") {
                musicFavorites = musicFavorites.filter((favorite) => favorite.sourceUrl !== item.sourceUrl);
                saveYouTubePlaylist();
                renderMusicPlaylist();
            } else if (musicLibraryView === "history") {
                musicHistory = musicHistory.filter((entry) => entry.sourceUrl !== item.sourceUrl);
                saveYouTubePlaylist();
                renderMusicPlaylist();
            } else {
                removeMusicTrack(visibleIndex);
            }
        });

        actions.append(playBtn, favoriteBtn, removeBtn);
        card.append(info, actions);
        musicPlaylistElement.append(card);
    });
}

function toggleMusicFavorite(track) {
    const existing = musicFavorites.some((item) => item.sourceUrl === track.sourceUrl);
    musicFavorites = existing ?
        musicFavorites.filter((item) => item.sourceUrl !== track.sourceUrl) :
        [{ name: track.name, sourceUrl: track.sourceUrl }, ...musicFavorites].slice(0, 100);
    saveYouTubePlaylist();
    renderMusicPlaylist();
}

function reorderMusicTrack(from, to) {
    const active = getActiveMusicPlaylist();
    if (from < 0 || from >= active.tracks.length || to < 0 || to >= active.tracks.length) return;
    const playingKey = currentMusicTrack?.key;
    const [track] = active.tracks.splice(from, 1);
    active.tracks.splice(to, 0, track);
    currentMusicIndex = playingKey ? active.tracks.findIndex((item) => item.key === playingKey) : -1;
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
}

function addMusicSearchResult(result, playNow) {
    const sourceUrl = `https://www.youtube.com/watch?v=${result.video_id}`;
    const parsed = parseYouTubeLink(sourceUrl);
    if (!parsed) {
        showToast("Video YouTube không hợp lệ.", "error");
        return;
    }

    const track = { ...parsed, name: result.title || parsed.defaultName, sourceUrl };
    const existingIndex = getActiveMusicPlaylist().tracks.findIndex((item) => item.key === parsed.key);
    const index = existingIndex >= 0 ? existingIndex : addMusicTrackToQueue(track);
    if (index < 0) return;
    const added = existingIndex < 0;

    if (playNow) {
        musicLibraryView = "playlist";
        renderMusicPlaylist();
        playMusicTrack(index);
    } else {
        showToast(added ? "Đã thêm video vào danh sách phát." : "Video đã có trong danh sách phát.");
    }
}

function renderMusicSearchResults(items) {
    if (!musicSearchResults) return;
    musicSearchResults.replaceChildren();
    for (const result of items) {
        if (!/^[A-Za-z0-9_-]{11}$/.test(result.video_id || "")) continue;
        const row = document.createElement("li");
        row.className = "music-search-result";

        const thumbnail = document.createElement("img");
        thumbnail.src = result.thumbnail_url || `https://i.ytimg.com/vi/${result.video_id}/mqdefault.jpg`;
        thumbnail.alt = "";
        thumbnail.loading = "lazy";

        const info = document.createElement("div");
        info.className = "music-search-result-info";
        const title = document.createElement("strong");
        title.textContent = result.title || "YouTube video";
        const channel = document.createElement("small");
        channel.textContent = result.channel || "YouTube";

        const actions = document.createElement("div");
        actions.className = "music-search-result-actions";
        const playButton = document.createElement("button");
        playButton.type = "button";
        playButton.textContent = "▶ Phát";
        playButton.addEventListener("click", () => addMusicSearchResult(result, true));
        const queueButton = document.createElement("button");
        queueButton.type = "button";
        queueButton.textContent = "＋ Thêm";
        queueButton.addEventListener("click", () => addMusicSearchResult(result, false));
        actions.append(playButton, queueButton);
        info.append(title, channel, actions);
        row.append(thumbnail, info);
        musicSearchResults.append(row);
    }
}

function updateMusicShareControls() {
    const isGroupChat = currentRoom.startsWith("group_");
    const canShare = Boolean(
        currentRoom &&
        socket?.readyState === WebSocket.OPEN
    );
    if (musicShareButton) {
        musicShareButton.disabled = !canShare || !currentMusicTrack;
        musicShareButton.classList.toggle("hidden", musicSyncActive);
        musicShareButton.textContent = isGroupChat ? "👥 Mời cả nhóm nghe/xem chung" : "👥 Mời nghe/xem chung";
    }
    if (musicLeaveShareButton) musicLeaveShareButton.classList.toggle("hidden", !musicSyncActive);
    updateSharedTheaterPlaybackButton();
    if (!musicShareStatus) return;
    if (musicSyncActive) {
        musicShareStatus.textContent = isGroupChat ?
            "Đang nghe/xem chung trong nhóm. Thành viên đều có thể điều khiển." :
            `Đang nghe/xem cùng ${currentTargetUser}. Cả hai đều có thể điều khiển.`;
    } else if (!canShare) {
        musicShareStatus.textContent = "Mở một cuộc trò chuyện để mời nghe/xem chung.";
    } else if (!currentMusicTrack) {
        musicShareStatus.textContent = "Phát một video YouTube trước khi gửi lời mời.";
    } else {
        musicShareStatus.textContent = isGroupChat ?
            "Mời cả nhóm để tự động mở rạp xem chung cho thành viên đang trực tuyến." :
            "Mời đối phương để tự động mở rạp xem chung trên cả hai thiết bị.";
    }
}

function updateMusicTransportControls() {
    if (musicStopButton) musicStopButton.disabled = !currentMusicTrack;
    if (musicPreviousButton) musicPreviousButton.disabled = currentMusicIndex <= 0;
    if (musicNextButton) musicNextButton.disabled = musicPlaylist.length < 2 ||
        (!musicShuffle && musicRepeatMode !== "all" &&
            (currentMusicIndex < 0 || currentMusicIndex >= musicPlaylist.length - 1));
    if (musicToggleButton) musicToggleButton.disabled = !currentMusicTrack;
    if (musicMiniTitle) musicMiniTitle.textContent = currentMusicTrack?.name || "Chưa phát nhạc";
    if (musicMiniStatus) {
        musicMiniStatus.textContent = musicPlaybackStatus?.textContent || "Mở trình phát để chọn video";
    }
    updateMusicPlaybackButtons();
}

function formatMusicTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
    const total = Math.floor(seconds);
    const minutes = Math.floor(total / 60);
    return `${minutes}:${String(total % 60).padStart(2, "0")}`;
}

function updateMusicPlaybackButtons() {
    const isPlaying = youtubePlayerReady && youtubePlayer?.getPlayerState() === 1;
    const label = isPlaying ? "Ⅱ Tạm dừng" : "▶ Phát";
    if (musicToggleButton) {
        musicToggleButton.textContent = label;
        musicToggleButton.setAttribute("aria-label", isPlaying ? "Tạm dừng" : "Phát");
    }
    if (musicMiniToggleButton) {
        musicMiniToggleButton.textContent = isPlaying ? "Ⅱ" : "▶";
        musicMiniToggleButton.setAttribute("aria-label", isPlaying ? "Tạm dừng" : "Phát");
    }
    updateSharedTheaterPlaybackButton();
}

function placeMusicPlayerFrame() {
    if (!musicYouTubeFrame) return;
    if (
        sharedTheaterScreen &&
        !sharedTheaterPanel?.classList.contains("hidden")
    ) {
        sharedTheaterScreen.append(musicYouTubeFrame);
        return;
    }
    if (musicMiniVisible && musicMiniScreen) {
        musicMiniScreen.append(musicYouTubeFrame);
        return;
    }
    if (musicEmbedWrap && musicEmbedEmpty) {
        musicEmbedWrap.insertBefore(musicYouTubeFrame, musicEmbedEmpty);
    }
}

function setMusicMiniVisible(visible) {
    if (visible && !currentMusicTrack) return;
    musicMiniVisible = visible;
    musicMiniPlayer?.classList.toggle("hidden", !visible);
    if (visible) musicModal?.classList.add("hidden");
    placeMusicPlayerFrame();
    updateMusicTransportControls();
}

function updateMusicProgress() {
    const duration = youtubePlayerReady && youtubePlayer ? youtubePlayer.getDuration() || 0 : 0;
    const position = youtubePlayerReady && youtubePlayer ? youtubePlayer.getCurrentTime() || 0 : 0;
    if (!musicSeeking) {
        const value = duration > 0 ? Math.round((position / duration) * 1000) : 0;
        if (musicProgressRange) musicProgressRange.value = String(value);
        if (musicMiniProgress) musicMiniProgress.value = String(value);
    }
    if (musicCurrentTime) musicCurrentTime.textContent = formatMusicTime(position);
    if (musicDuration) musicDuration.textContent = formatMusicTime(duration);
    if (musicMiniTitle) musicMiniTitle.textContent = currentMusicTrack?.name || "Chưa phát nhạc";
    if (musicMiniStatus) {
        musicMiniStatus.textContent = musicPlaybackStatus?.textContent || "Mở trình phát để chọn video";
    }
    updateMusicPlaybackButtons();
}

function seekMusicToRange(range) {
    if (!youtubePlayerReady || !youtubePlayer) return;
    const duration = youtubePlayer.getDuration() || 0;
    if (!duration) return;
    const position = (Number(range.value) / 1000) * duration;
    youtubePlayer.seekTo(position, true);
    if (musicSyncActive) broadcastSharedPlaybackState(
        youtubePlayer.getPlayerState() === 2 ? "paused" : "playing",
    );
    updateMusicProgress();
}

function toggleMusicPlayback() {
    if (!currentMusicTrack) return;
    if (musicSyncActive) {
        toggleSharedPlayback();
        return;
    }
    const state = youtubePlayerReady && youtubePlayer ? youtubePlayer.getPlayerState() : -1;
    if (state === 1) {
        youtubePlayer.pauseVideo();
    } else if (state === 2) {
        youtubePlayer.playVideo();
    } else {
        loadMusicInPlayer(currentMusicTrack, { playbackState: "playing" }).catch((error) => {
            console.error("Không thể phát video:", error);
            showMusicPlaybackError(error.message || "Không thể phát video.");
        });
    }
}

function playNextMusicTrack(ended = false) {
    if (!musicPlaylist.length) return;
    if (ended && musicRepeatMode === "one" && currentMusicIndex >= 0) {
        playMusicTrack(currentMusicIndex);
        return;
    }
    if (musicShuffle && musicPlaylist.length > 1) {
        const choices = musicPlaylist.map((_, index) => index).filter((index) => index !== currentMusicIndex);
        playMusicTrack(choices[Math.floor(Math.random() * choices.length)]);
        return;
    }
    const nextIndex = currentMusicIndex + 1;
    if (nextIndex < musicPlaylist.length) {
        playMusicTrack(nextIndex);
    } else if (musicRepeatMode === "all") {
        playMusicTrack(0);
    } else if (ended) {
        if (musicPlaybackStatus) musicPlaybackStatus.textContent = "Đã phát hết playlist.";
    }
}

function updateSharedTheaterPlaybackButton() {
    if (!sharedTheaterPlayPauseButton) return;
    const isPlaying = youtubePlayerReady && youtubePlayer?.getPlayerState() === 1;
    sharedTheaterPlayPauseButton.textContent = isPlaying ? "Ⅱ Tạm dừng" : "▶ Phát";
    sharedTheaterPlayPauseButton.setAttribute(
        "aria-label",
        isPlaying ? "Tạm dừng cho cả hai" : "Phát cho cả hai",
    );
    sharedTheaterPlayPauseButton.disabled = !currentMusicTrack;
    if (sharedTheaterStopButton) sharedTheaterStopButton.disabled = !currentMusicTrack;
    if (sharedTheaterParticipants) {
        const participants = [...musicSharedParticipants];
        sharedTheaterParticipants.textContent = participants.length > 1 ?
            `Đang xem cùng: ${participants.join(", ")}` : "Chỉ bạn đang xem";
    }
}

function setSharedTheaterVisible(visible) {
    if (!sharedTheaterPanel) return;
    sharedTheaterPanel.classList.toggle("hidden", !visible);
    if (visible) {
        musicModal?.classList.add("hidden");
        musicMiniVisible = false;
        musicMiniPlayer?.classList.add("hidden");
        placeMusicPlayerFrame();
        sharedTheaterPanel.classList.remove("is-collapsed");
        if (sharedTheaterCollapseButton) {
            sharedTheaterCollapseButton.textContent = "Thu nhỏ";
            sharedTheaterCollapseButton.setAttribute("aria-expanded", "true");
        }
    } else {
        placeMusicPlayerFrame();
    }
    if (sharedTheaterTitle) {
        sharedTheaterTitle.textContent = currentMusicTrack?.name || "Đang chờ video...";
    }
    updateSharedTheaterPlaybackButton();
}

function clearMusicPlaybackDisplay(message) {
    setSharedTheaterVisible(false);
    if (musicYouTubeFrame) musicYouTubeFrame.classList.add("hidden");
    if (musicEmbedEmpty) musicEmbedEmpty.classList.remove("hidden");
    if (musicOpenSource) musicOpenSource.classList.add("hidden");
    if (musicPlaybackStatus) musicPlaybackStatus.textContent = message;
    updateSharedTheaterPlaybackButton();
}

function resetMusicSyncSession(notifyPartner = false) {
    if (notifyPartner && pendingMusicInvite) sendMusicSignal({ action: "decline" });
    if (notifyPartner && (musicSyncActive || outgoingMusicInvite)) {
        sendMusicSignal({ action: "leave" });
    }
    setSharedTheaterVisible(false);
    pendingMusicInvite = null;
    if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
    musicSyncActive = false;
    musicSyncRoom = "";
    musicSyncLeader = "";
    musicSharedParticipants.clear();
    pendingMusicPlaybackCommand = null;
    outgoingMusicInvite = false;
    updateMusicShareControls();
}

function sendMusicSignal(data) {
    if (socket?.readyState !== WebSocket.OPEN || !currentRoom) return false;
    socket.send(JSON.stringify({ type: "music_sync", ...data }));
    return true;
}

function getMusicSnapshot(action) {
    let videoId = currentMusicTrack?.videoId || "";
    if (!videoId && !currentMusicTrack?.playlistId && youtubePlayerReady && youtubePlayer) {
        videoId = youtubePlayer.getVideoData()?.video_id || "";
    }
    const playlistId = currentMusicTrack?.playlistId || "";
    const playerState = youtubePlayerReady && youtubePlayer ? youtubePlayer.getPlayerState() : -1;
    const playbackState = playerState === 2 ? "paused" :
        playerState === 0 || (playerState === -1 && youtubePlayerReady) ? "ended" : "playing";
    const position = youtubePlayerReady && youtubePlayer ?
        Math.max(0, Math.min(86400, youtubePlayer.getCurrentTime() || 0)) : 0;
    return {
        action,
        video_id: videoId,
        playlist_id: playlistId,
        title: currentMusicTrack?.name || "YouTube",
        position,
        playback_state: playbackState,
    };
}

function sendMusicState() {
    if (!musicSyncActive || currentRoom !== musicSyncRoom) return;
    if (sendMusicSignal(getMusicSnapshot("state"))) {
        musicSyncLeader = currentUsername;
        lastMusicHeartbeatAt = Date.now();
    }
}

function markMusicPlaybackCommand(playbackState, force = false) {
    if (!force && youtubePlayerReady && youtubePlayer) {
        const playerState = youtubePlayer.getPlayerState();
        if (
            (playbackState === "playing" && playerState === 1) ||
            (playbackState === "paused" && playerState === 2) ||
            (playbackState === "ended" && [0, -1].includes(playerState))
        ) {
            return;
        }
    }
    pendingMusicPlaybackCommand = {
        playbackState,
        expiresAt: Date.now() + 12000,
        trackKey: currentMusicTrack?.key ||
            `${currentMusicTrack?.videoId || ""}:${currentMusicTrack?.playlistId || ""}`,
    };
}

function isPendingMusicPlaybackCommand() {
    if (!pendingMusicPlaybackCommand) return false;
    if (Date.now() >= pendingMusicPlaybackCommand.expiresAt) {
        pendingMusicPlaybackCommand = null;
        return false;
    }
    return true;
}

function consumeMusicPlaybackCommand(state) {
    if (!isPendingMusicPlaybackCommand()) return false;
    const expectedState = pendingMusicPlaybackCommand.playbackState;
    const expectedTrackKey = pendingMusicPlaybackCommand.trackKey;
    const actualTrackKey = currentMusicTrack?.key ||
        `${currentMusicTrack?.videoId || ""}:${currentMusicTrack?.playlistId || ""}`;
    if (expectedTrackKey !== actualTrackKey) return true;
    const expectedVideoId = currentMusicTrack?.videoId;
    const actualVideoId = youtubePlayerReady ? youtubePlayer?.getVideoData()?.video_id : "";
    if (expectedVideoId && actualVideoId && expectedVideoId !== actualVideoId) return true;
    const matchesExpectedState = (
        (expectedState === "playing" && state === 1) ||
        (expectedState === "paused" && state === 2) ||
        (expectedState === "ended" && [0, -1].includes(state))
    );
    if (matchesExpectedState) pendingMusicPlaybackCommand = null;
    return true;
}

function destroyYouTubePlayer() {
    musicLoadGeneration++;
    youtubePlayerInstanceGeneration++;
    const playerToDestroy = youtubePlayer;
    youtubePlayer = null;
    youtubePlayerReady = false;
    youtubePlayerPromise = null;
    pendingMusicPlaybackCommand = null;
    lastObservedMusicTime = null;
    if (youtubeBufferingTimeoutId !== null) {
        window.clearTimeout(youtubeBufferingTimeoutId);
        youtubeBufferingTimeoutId = null;
    }
    if (playerToDestroy) {
        try {
            playerToDestroy.destroy();
        } catch (error) {
            console.error("Không thể đóng trình phát YouTube:", error);
        }
    }
    if (musicYouTubeFrame) {
        const playerPlaceholder = document.createElement("div");
        playerPlaceholder.id = "music-youtube-player";
        musicYouTubeFrame.replaceChildren(playerPlaceholder);
    }
}

function broadcastSharedPlaybackState(playbackState) {
    if (!musicSyncActive) return;
    const snapshot = getMusicSnapshot("state");
    snapshot.playback_state = playbackState;
    markMusicPlaybackCommand(playbackState);
    sendMusicSignal(snapshot);
    musicSyncLeader = currentUsername;
    lastMusicHeartbeatAt = Date.now();
}

function toggleSharedPlayback() {
    if (!musicSyncActive || !currentMusicTrack) return;
    const playerState = youtubePlayerReady && youtubePlayer ? youtubePlayer.getPlayerState() : -1;
    const isPlaying = playerState === 1;
    const playbackState = isPlaying ? "paused" : "playing";
    broadcastSharedPlaybackState(playbackState);
    if (playbackState === "playing" && youtubePlayerReady && youtubePlayer) {
        if ([0, 5, -1].includes(playerState)) {
            loadMusicInPlayer(currentMusicTrack, { position: 0, playbackState }).catch((error) => {
                console.error("Không thể tiếp tục phát video chung:", error);
                showMusicPlaybackError(error.message || "Không thể phát video.");
            });
        } else {
            youtubePlayer.playVideo();
        }
    } else if (playbackState === "paused" && youtubePlayerReady && youtubePlayer) {
        youtubePlayer.pauseVideo();
    } else {
        loadMusicInPlayer(currentMusicTrack, { playbackState }).catch((error) => {
            console.error("Không thể điều khiển phát chung:", error);
            showMusicPlaybackError(error.message || "Không thể điều khiển video.");
        });
    }
    updateSharedTheaterPlaybackButton();
}

function stopSharedPlayback() {
    if (!musicSyncActive || !currentMusicTrack) return;
    broadcastSharedPlaybackState("ended");
    destroyYouTubePlayer();
    lastObservedMusicTime = 0;
    clearMusicPlaybackDisplay("Đã dừng phát trên tất cả thiết bị.");
}

function showMusicPlaybackError(message) {
    musicPlaybackError = message;
    if (musicPlaybackStatus) {
        musicPlaybackStatus.textContent = message;
        musicPlaybackStatus.classList.add("error");
    }
    if (musicFeedback) {
        musicFeedback.textContent = message;
        musicFeedback.classList.add("error");
    }
}

function clearMusicPlaybackError() {
    musicPlaybackError = "";
    if (musicPlaybackStatus) musicPlaybackStatus.classList.remove("error");
    if (musicFeedback) {
        musicFeedback.textContent = "";
        musicFeedback.classList.remove("error");
    }
}

function setMusicPlaybackStatus(message) {
    if (!musicPlaybackError && musicPlaybackStatus) musicPlaybackStatus.textContent = message;
    if (!musicPlaybackError && musicMiniStatus) musicMiniStatus.textContent = message;
}

function createYouTubePlayerFrame(track) {
    const target = document.getElementById("music-youtube-player");
    if (!target) throw new Error("Không tìm thấy khung phát video.");
    if (!track.videoId && !track.playlistId) {
        throw new Error("Lời mời không có video hoặc playlist YouTube hợp lệ.");
    }

    const iframe = document.createElement("iframe");
    iframe.id = "music-youtube-player";
    iframe.title = "Trình phát YouTube";
    iframe.width = "100%";
    iframe.height = "100%";
    iframe.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture");
    iframe.setAttribute("allowfullscreen", "");
    iframe.setAttribute("referrerpolicy", "origin");

    const videoUrl = track.videoId ?
        new URL(`/embed/${encodeURIComponent(track.videoId)}`, "https://www.youtube.com") :
        new URL("/embed/videoseries", "https://www.youtube.com");
    videoUrl.searchParams.set("autoplay", "1");
    videoUrl.searchParams.set("controls", "1");
    videoUrl.searchParams.set("enablejsapi", "1");
    videoUrl.searchParams.set("origin", location.origin);
    videoUrl.searchParams.set("playsinline", "1");
    videoUrl.searchParams.set("rel", "0");
    videoUrl.searchParams.set("widget_referrer", location.href);
    if (track.playlistId) videoUrl.searchParams.set("list", track.playlistId);

    iframe.src = videoUrl.href;
    target.replaceWith(iframe);
    return iframe;
}

function loadYouTubeApi() {
    if (window.YT?.Player) return Promise.resolve(window.YT);
    if (!youtubeApiPromise) {
        youtubeApiPromise = new Promise((resolve, reject) => {
            const timeoutId = window.setTimeout(
                () => reject(new Error("YouTube không phản hồi. Hãy kiểm tra kết nối Internet rồi thử lại.")),
                YOUTUBE_PLAYER_TIMEOUT_MS,
            );
            const previousCallback = window.onYouTubeIframeAPIReady;
            window.onYouTubeIframeAPIReady = () => {
                window.clearTimeout(timeoutId);
                try {
                    if (typeof previousCallback === "function") previousCallback();
                } finally {
                    resolve(window.YT);
                }
            };
            const script = document.createElement("script");
            script.src = "https://www.youtube.com/iframe_api";
            script.onerror = () => {
                window.clearTimeout(timeoutId);
                reject(new Error("Không thể tải YouTube. Kiểm tra kết nối Internet hoặc thử mở video trực tiếp."));
            };
            document.head.append(script);
        }).catch((error) => {
            youtubeApiPromise = null;
            throw error;
        });
    }
    return youtubeApiPromise;
}

function ensureYouTubePlayer() {
    if (youtubePlayerReady && youtubePlayer) return Promise.resolve(youtubePlayer);
    if (youtubePlayerPromise) return youtubePlayerPromise;
    const ensureGeneration = youtubePlayerInstanceGeneration;
    youtubePlayerPromise = loadYouTubeApi().then((YT) => new Promise((resolve, reject) => {
        const timeoutId = window.setTimeout(
            () => reject(new Error("YouTube chưa tạo được trình phát. Hãy thử tải lại hoặc mở video trên YouTube.")),
            YOUTUBE_PLAYER_TIMEOUT_MS,
        );
        if (ensureGeneration !== youtubePlayerInstanceGeneration) {
            window.clearTimeout(timeoutId);
            resolve(null);
            return;
        }
        const playerFrame = createYouTubePlayerFrame(currentMusicTrack || {});
        const playerInstanceGeneration = ++youtubePlayerInstanceGeneration;
        youtubePlayer = new YT.Player(playerFrame, {
            events: {
                onReady: (event) => {
                    window.clearTimeout(timeoutId);
                    if (playerInstanceGeneration !== youtubePlayerInstanceGeneration) {
                        resolve(event.target);
                        return;
                    }
                    youtubePlayerReady = true;
                    const iframe = event.target.getIframe();
                    iframe.title = "Trình phát YouTube";
                    iframe.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture");
                    iframe.setAttribute("allowfullscreen", "");
                    setMusicPlaybackStatus("Đã kết nối YouTube; đang tải video...");
                    resolve(event.target);
                },
                onAutoplayBlocked: () => {
                    setMusicPlaybackStatus("Trình duyệt chặn tự phát. Hãy nhấn Play trong khung video.");
                },
                onStateChange: (event) => {
                    if (playerInstanceGeneration !== youtubePlayerInstanceGeneration) return;
                    if (youtubeBufferingTimeoutId !== null) {
                        window.clearTimeout(youtubeBufferingTimeoutId);
                        youtubeBufferingTimeoutId = null;
                    }
                    if (event.data === YT.PlayerState.PLAYING) {
                        clearMusicPlaybackError();
                        setMusicPlaybackStatus("Đang phát qua YouTube...");
                    } else if (event.data === YT.PlayerState.BUFFERING) {
                        setMusicPlaybackStatus("Đang tải video từ YouTube...");
                        youtubeBufferingTimeoutId = window.setTimeout(() => {
                            youtubeBufferingTimeoutId = null;
                            if (youtubePlayer?.getPlayerState() === YT.PlayerState.BUFFERING) {
                                setMusicPlaybackStatus("Video tải quá lâu. Kiểm tra mạng hoặc chọn “Mở trên YouTube”.");
                            }
                        }, 12000);
                    } else if (event.data === YT.PlayerState.PAUSED) {
                        setMusicPlaybackStatus("Đã tạm dừng.");
                    } else if (event.data === YT.PlayerState.ENDED) {
                        setMusicPlaybackStatus("Video đã phát xong.");
                    }
                    updateSharedTheaterPlaybackButton();
                    updateMusicPlaybackButtons();
                    lastObservedMusicTime = youtubePlayer.getCurrentTime() || 0;
                    if (
                        !consumeMusicPlaybackCommand(event.data) &&
                        [YT.PlayerState.PLAYING, YT.PlayerState.PAUSED, YT.PlayerState.ENDED].includes(event.data)
                    ) {
                        sendMusicState();
                    }
                    if (event.data === YT.PlayerState.ENDED) {
                        if (!musicSyncActive || musicSyncLeader === currentUsername) {
                            destroyYouTubePlayer();
                            lastObservedMusicTime = 0;
                            playNextMusicTrack(true);
                            if (
                                currentMusicIndex >= musicPlaylist.length - 1 &&
                                musicRepeatMode !== "all" &&
                                musicPlaybackStatus
                            ) {
                                clearMusicPlaybackDisplay("Video đã phát xong.");
                            }
                        }
                    }
                },
                onError: (event) => {
                    window.clearTimeout(timeoutId);
                    if (playerInstanceGeneration !== youtubePlayerInstanceGeneration) return;
                    const reason = event.data === 101 || event.data === 150 ?
                        "Chủ video không cho phép phát trong khung nhúng." :
                        event.data === 153 ? "YouTube không nhận được thông tin trang nhúng. Hãy tải lại trang rồi thử lại." :
                            event.data === 100 ? "Video không tồn tại, đã bị xóa hoặc đang ở chế độ riêng tư." :
                            "YouTube không thể phát nội dung này.";
                    const message = `${reason} Hãy chọn “Mở trên YouTube” hoặc thử video khác (mã ${event.data}).`;
                    showMusicPlaybackError(message);
                    reject(new Error(message));
                },
            },
        });
    })).catch((error) => {
        youtubePlayerPromise = null;
        throw error;
    });
    return youtubePlayerPromise;
}

async function loadMusicInPlayer(track, { position = 0, playbackState = "playing" } = {}) {
    const loadGeneration = ++musicLoadGeneration;
    markMusicPlaybackCommand(playbackState, true);
    if (sharedTheaterTitle && musicSyncActive) sharedTheaterTitle.textContent = track.name;
    if (musicYouTubeFrame) musicYouTubeFrame.classList.remove("hidden");
    if (musicEmbedEmpty) musicEmbedEmpty.classList.add("hidden");
    if (musicOpenSource) {
        musicOpenSource.href = track.sourceUrl ||
            (track.videoId ? `https://www.youtube.com/watch?v=${encodeURIComponent(track.videoId)}` : "");
        musicOpenSource.classList.toggle("hidden", !track.sourceUrl && !track.videoId);
    }
    if (musicTrackName) musicTrackName.textContent = track.name;
    clearMusicPlaybackError();
    if (musicPlaybackStatus) {
        musicPlaybackStatus.textContent = "Đang kết nối với YouTube...";
    }
    updateMusicTransportControls();
    updateMusicShareControls();
    const player = await ensureYouTubePlayer();
    const requestedTrackKey = track.key ||
        `${track.videoId || ""}:${track.playlistId || ""}`;
    const activeTrackKey = currentMusicTrack?.key ||
        `${currentMusicTrack?.videoId || ""}:${currentMusicTrack?.playlistId || ""}`;
    if (!player || loadGeneration !== musicLoadGeneration || requestedTrackKey !== activeTrackKey) return;
    markMusicPlaybackCommand(playbackState, true);
    lastObservedMusicTime = position;
    if (playbackState === "ended") {
        player.stopVideo();
    } else if (track.videoId) {
        if (playbackState === "playing") {
            player.loadVideoById({ videoId: track.videoId, startSeconds: position });
        } else {
            player.cueVideoById({ videoId: track.videoId, startSeconds: position });
        }
    } else if (track.playlistId) {
        const options = { listType: "playlist", list: track.playlistId, index: 0 };
        if (playbackState === "playing") player.loadPlaylist(options);
        else player.cuePlaylist(options);
        if (playbackState === "paused" && position > 0) {
            window.setTimeout(() => player.seekTo(position, true), 1200);
        }
    }
    if (playbackState === "paused" && track.videoId) {
        window.setTimeout(() => player.pauseVideo(), 600);
    }
}

async function playMusicTrack(index) {
    if (index < 0 || index >= musicPlaylist.length) return;
    currentMusicIndex = index;
    currentMusicTrack = musicPlaylist[index];
    addMusicHistory(currentMusicTrack);
    renderMusicPlaylist();
    updateMusicShareControls();
    updateMusicTransportControls();
    try {
        await loadMusicInPlayer(currentMusicTrack);
        if (musicSyncActive) sendMusicState();
    } catch (error) {
        console.error("Không thể phát nội dung YouTube:", error);
        if (musicPlaybackStatus) musicPlaybackStatus.textContent = error.message || "Không thể phát nội dung YouTube.";
    }
}

function applyRemoteMusicState(data) {
    if (!musicSyncActive || currentRoom !== musicSyncRoom) return;
    const stateGeneration = ++remoteMusicStateGeneration;
    const incomingKey = `${data.video_id || ""}:${data.playlist_id || ""}`;
    const activeKey = currentMusicTrack?.key ||
        `${currentMusicTrack?.videoId || ""}:${currentMusicTrack?.playlistId || ""}`;
    const trackChanged = incomingKey !== activeKey;
    const track = {
        key: incomingKey,
        videoId: data.video_id || "",
        playlistId: data.playlist_id || "",
        name: data.title || "YouTube",
        sourceUrl: data.video_id ?
            `https://www.youtube.com/watch?v=${encodeURIComponent(data.video_id)}` :
            `https://www.youtube.com/playlist?list=${encodeURIComponent(data.playlist_id)}`,
    };
    if (trackChanged) {
        currentMusicTrack = track;
        currentMusicIndex = addMusicTrackToQueue(track);
        addMusicHistory(track);
        renderMusicPlaylist();
        loadMusicInPlayer(track, {
            position: data.position,
            playbackState: data.playback_state,
        }).catch((error) => console.error("Không thể đồng bộ trình phát:", error));
        return;
    }
    updateMusicShareControls();
    musicSyncLeader = data.sender;
    lastMusicHeartbeatAt = Date.now();
    if (data.playback_state === "ended") {
        markMusicPlaybackCommand("ended", true);
        destroyYouTubePlayer();
        lastObservedMusicTime = 0;
        clearMusicPlaybackDisplay("Đã dừng phát trên tất cả thiết bị.");
        return;
    }
    if (musicYouTubeFrame) musicYouTubeFrame.classList.remove("hidden");
    if (musicEmbedEmpty) musicEmbedEmpty.classList.add("hidden");
    if (musicPlaybackError && !trackChanged) return;

    markMusicPlaybackCommand(data.playback_state, trackChanged);
    ensureYouTubePlayer().then((player) => {
        if (
            !player ||
            stateGeneration !== remoteMusicStateGeneration ||
            !musicSyncActive ||
            currentRoom !== musicSyncRoom
        ) return;
        const currentPosition = player.getCurrentTime() || 0;
        const currentState = player.getPlayerState();
        const positionDifference = Math.abs(currentPosition - data.position);
        const needsSeek = data.playback_state === "playing" ?
            positionDifference > 2 :
            positionDifference > 0.25;
        if (trackChanged || currentState < 0 || currentState === 5) {
            loadMusicInPlayer(track, {
                position: data.position,
                playbackState: data.playback_state,
            }).catch((error) => console.error("Không thể đồng bộ trình phát:", error));
        } else {
            if (needsSeek) player.seekTo(data.position, true);
            if (data.playback_state === "playing" && currentState !== 1) player.playVideo();
            if (data.playback_state === "paused" && currentState !== 2) player.pauseVideo();
        }
    }).catch((error) => {
        console.error("Không thể đồng bộ trình phát YouTube:", error);
        showMusicPlaybackError(error.message || "Không tải được YouTube. Hãy kiểm tra kết nối rồi thử lại.");
    });
}

function handleMusicSyncEvent(data) {
    if (data.sender === currentUsername) return;
    if (data.action === "invite") {
        pendingMusicInvite = null;
        if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
        musicSyncActive = true;
        musicSyncRoom = currentRoom;
        musicSyncLeader = data.sender;
        musicSharedParticipants = new Set([data.sender, currentUsername]);
        outgoingMusicInvite = false;
        currentMusicTrack = {
            key: `${data.video_id || ""}:${data.playlist_id || ""}`,
            videoId: data.video_id || "",
            playlistId: data.playlist_id || "",
            name: data.title || "YouTube",
            sourceUrl: data.video_id ?
                `https://www.youtube.com/watch?v=${encodeURIComponent(data.video_id)}` :
                `https://www.youtube.com/playlist?list=${encodeURIComponent(data.playlist_id)}`,
        };
        currentMusicIndex = addMusicTrackToQueue(currentMusicTrack);
        renderMusicPlaylist();
        setSharedTheaterVisible(true);
        updateMusicShareControls();
        loadMusicInPlayer(currentMusicTrack, {
            position: data.position,
            playbackState: data.playback_state,
        }).catch((error) => {
            console.error("Không thể mở rạp xem chung:", error);
            showMusicPlaybackError(error.message || "Không thể mở video được chia sẻ.");
        });
        if (!sendMusicSignal({ action: "join" }) && musicShareStatus) {
            musicShareStatus.textContent = "Không gửi được xác nhận tham gia. Hãy thử kết nối lại.";
        }
        return;
    }
    if (data.action === "decline" && (data.sender === currentTargetUser || currentRoom.startsWith("group_"))) {
        if (musicShareStatus) musicShareStatus.textContent = `${data.sender} chưa tham gia nghe/xem chung.`;
        outgoingMusicInvite = false;
        return;
    }
    if (data.action === "join") {
        if (musicSyncActive && currentRoom === musicSyncRoom) {
            musicSharedParticipants.add(currentUsername);
            musicSharedParticipants.add(data.sender);
            updateSharedTheaterPlaybackButton();
        }
        if (!outgoingMusicInvite) return;
        musicSharedParticipants.add(currentUsername);
        musicSharedParticipants.add(data.sender);
        outgoingMusicInvite = false;
        musicSyncActive = true;
        musicSyncRoom = currentRoom;
        musicSyncLeader = data.sender;
        setSharedTheaterVisible(true);
        updateMusicShareControls();
        sendMusicState();
        return;
    }
    if (data.action === "state") {
        musicSharedParticipants.add(data.sender);
        updateSharedTheaterPlaybackButton();
        if (pendingMusicInvite?.sender === data.sender && !musicSyncActive) {
            pendingMusicInvite = data;
            if (musicInviteDescription) {
                musicInviteDescription.textContent = `${data.sender} đang phát “${data.title}”. Bạn có thể tham gia bất cứ lúc nào.`;
            }
        }
        if (musicSyncActive && currentRoom === musicSyncRoom) {
            if (sharedTheaterTitle) sharedTheaterTitle.textContent = data.title || "YouTube";
            applyRemoteMusicState(data);
        }
        return;
    }
    if (data.action === "leave" && pendingMusicInvite?.sender === data.sender) {
        pendingMusicInvite = null;
        if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
        return;
    }
    if (data.action === "leave" && musicSyncActive && currentRoom === musicSyncRoom) {
        musicSharedParticipants.delete(data.sender);
        updateSharedTheaterPlaybackButton();
        if (currentRoom.startsWith("group_")) {
            if (musicShareStatus) musicShareStatus.textContent = `${data.sender} đã rời rạp xem chung.`;
            return;
        }
        musicSyncActive = false;
        musicSyncRoom = "";
        musicSyncLeader = "";
        setSharedTheaterVisible(false);
        updateMusicShareControls();
        if (musicShareStatus) musicShareStatus.textContent = `${data.sender} đã rời phiên nghe/xem chung. Nhạc của bạn vẫn tiếp tục phát.`;
    }
}

if (musicShareButton) {
    musicShareButton.addEventListener("click", () => {
        if (!currentMusicTrack) return;
        if (!sendMusicSignal(getMusicSnapshot("invite"))) {
            if (musicShareStatus) musicShareStatus.textContent = "Hãy kết nối lại cuộc trò chuyện rồi thử mời lại.";
            return;
        }
        outgoingMusicInvite = true;
        musicSharedParticipants = new Set([currentUsername]);
        if (!currentRoom.startsWith("group_")) {
            musicSyncActive = true;
            musicSyncRoom = currentRoom;
            musicSyncLeader = currentUsername;
        }
        setSharedTheaterVisible(true);
        updateMusicShareControls();
        if (musicShareStatus) {
            musicShareStatus.textContent = currentRoom.startsWith("group_") ?
                "Đã mời thành viên đang trực tuyến trong nhóm xem chung." :
                `Đã gửi lời mời nghe/xem chung cho ${currentTargetUser}.`;
        }
    });
}

if (musicLeaveShareButton) {
    musicLeaveShareButton.addEventListener("click", () => {
        sendMusicSignal({ action: "leave" });
        musicSharedParticipants.delete(currentUsername);
        musicSyncActive = false;
        musicSyncRoom = "";
        musicSyncLeader = "";
        setSharedTheaterVisible(false);
        updateMusicShareControls();
        if (musicShareStatus) musicShareStatus.textContent = "Đã rời nghe/xem chung; nhạc của bạn vẫn tiếp tục phát.";
    });
}

sharedTheaterCollapseButton?.addEventListener("click", () => {
    const collapsed = sharedTheaterPanel?.classList.toggle("is-collapsed") || false;
    sharedTheaterCollapseButton.textContent = collapsed ? "Mở rộng" : "Thu nhỏ";
    sharedTheaterCollapseButton.setAttribute("aria-expanded", String(!collapsed));
});
sharedTheaterLeaveButton?.addEventListener("click", () => musicLeaveShareButton?.click());
sharedTheaterPlayPauseButton?.addEventListener("click", toggleSharedPlayback);
sharedTheaterStopButton?.addEventListener("click", stopSharedPlayback);

if (musicInviteAcceptButton) {
    musicInviteAcceptButton.addEventListener("click", () => {
        if (!pendingMusicInvite || !currentTargetUser) return;
        const invite = pendingMusicInvite;
        pendingMusicInvite = null;
        if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
        musicSyncActive = true;
        musicSyncRoom = currentRoom;
        musicSyncLeader = invite.sender;
        outgoingMusicInvite = false;
        musicSharedParticipants = new Set([invite.sender, currentUsername]);
        setSharedTheaterVisible(true);
        const track = {
            key: `${invite.video_id || ""}:${invite.playlist_id || ""}`,
            videoId: invite.video_id || "",
            playlistId: invite.playlist_id || "",
            name: invite.title || "YouTube",
            sourceUrl: invite.video_id ?
                `https://www.youtube.com/watch?v=${encodeURIComponent(invite.video_id)}` :
                `https://www.youtube.com/playlist?list=${encodeURIComponent(invite.playlist_id)}`,
        };
        currentMusicTrack = track;
        currentMusicIndex = addMusicTrackToQueue(track);
        renderMusicPlaylist();
        updateMusicShareControls();
        loadMusicInPlayer(track, {
            position: invite.position,
            playbackState: invite.playback_state,
        }).catch((error) => {
            console.error("Không thể tham gia phiên nghe/xem chung:", error);
            showMusicPlaybackError(error.message || "Không thể tải video. Hãy thử mở video trực tiếp trên YouTube.");
        });
        sendMusicSignal({ action: "join" });
    });
}

if (musicInviteDeclineButton) {
    musicInviteDeclineButton.addEventListener("click", () => {
        if (pendingMusicInvite) sendMusicSignal({ action: "decline" });
        pendingMusicInvite = null;
        if (musicInviteBanner) musicInviteBanner.classList.add("hidden");
    });
}

window.setInterval(() => {
    updateMusicProgress();
    if (!youtubePlayerReady || !youtubePlayer) return;
    const now = Date.now();
    const position = youtubePlayer.getCurrentTime() || 0;
    const state = youtubePlayer.getPlayerState();
    if (
        musicSyncActive &&
        !isPendingMusicPlaybackCommand() &&
        lastObservedMusicTime !== null &&
        state !== 1 &&
        Math.abs(position - lastObservedMusicTime) > 2
    ) {
        sendMusicState();
    } else if (
        musicSyncActive &&
        musicSyncLeader === currentUsername &&
        state === 1 &&
        now - lastMusicHeartbeatAt >= 5000
    ) {
        sendMusicState();
    }
    lastObservedMusicTime = position;
}, 1000);

function removeMusicTrack(index) {
    musicPlaylist.splice(index, 1);
    if (currentMusicIndex === index) {
        if (musicSyncActive) sendMusicSignal({ ...getMusicSnapshot("state"), playback_state: "ended" });
        currentMusicIndex = -1;
        currentMusicTrack = null;
        if (youtubePlayerReady && youtubePlayer) youtubePlayer.stopVideo();
        if (musicYouTubeFrame) musicYouTubeFrame.classList.add("hidden");
        if (musicEmbedEmpty) musicEmbedEmpty.classList.remove("hidden");
        if (musicOpenSource) musicOpenSource.classList.add("hidden");
        if (musicTrackName) musicTrackName.textContent = "Chưa chọn bài hát";
        if (musicPlaybackStatus) musicPlaybackStatus.textContent = "Chọn link đã lưu hoặc dán link mới.";
    } else if (currentMusicIndex > index) {
        currentMusicIndex--;
    }
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
    updateMusicShareControls();
}

function loadYouTubePlaylist(username) {
    musicPlaylist = [];
    musicLibrary = [{ id: "default", name: "Danh sách của tôi", tracks: [] }];
    activeMusicPlaylistId = "default";
    musicFavorites = [];
    musicHistory = [];
    musicShuffle = false;
    musicRepeatMode = "off";
    musicLibraryView = "playlist";
    currentMusicIndex = -1;
    currentMusicTrack = null;
    if (musicYouTubeFrame) {
        musicYouTubeFrame.classList.add("hidden");
    }
    if (youtubePlayerReady && youtubePlayer) youtubePlayer.stopVideo();
    if (musicEmbedEmpty) musicEmbedEmpty.classList.remove("hidden");
    if (musicOpenSource) musicOpenSource.classList.add("hidden");
    if (musicTrackName) musicTrackName.textContent = "Chưa chọn bài hát";
    if (musicPlaybackStatus) musicPlaybackStatus.textContent = "Chọn link đã lưu hoặc dán link mới.";
    if (musicFeedback) {
        musicFeedback.textContent = "";
        musicFeedback.classList.remove("error");
    }
    try {
        const storedText = localStorage.getItem(musicStorageKey(username)) ||
            localStorage.getItem(legacyMusicStorageKey(username)) || "[]";
        const stored = JSON.parse(storedText);
        if (Array.isArray(stored)) {
            musicLibrary[0].tracks = normalizeMusicTracks(stored);
        } else if (stored && typeof stored === "object") {
            const playlists = Array.isArray(stored.playlists) ? stored.playlists : [];
            musicLibrary = playlists.slice(0, 30).flatMap((playlist, index) => {
                if (!playlist || typeof playlist.name !== "string") return [];
                return [{
                    id: typeof playlist.id === "string" ? playlist.id : `playlist-${index}`,
                    name: playlist.name.slice(0, 40),
                    tracks: normalizeMusicTracks(playlist.tracks),
                }];
            });
            if (!musicLibrary.length) musicLibrary = [{ id: "default", name: "Danh sách của tôi", tracks: [] }];
            activeMusicPlaylistId = musicLibrary.some((playlist) => playlist.id === stored.activePlaylistId) ?
                stored.activePlaylistId : musicLibrary[0].id;
            musicFavorites = normalizeMusicTracks(stored.favorites);
            musicHistory = normalizeMusicHistory(stored.history);
            musicShuffle = stored.shuffle === true;
            musicRepeatMode = ["off", "all", "one"].includes(stored.repeatMode) ? stored.repeatMode : "off";
        }
        getActiveMusicPlaylist();
    } catch (err) {
        console.error("Lỗi tải playlist YouTube:", err);
    }
    if (musicMiniPlayer) musicMiniPlayer.classList.add("hidden");
    musicMiniVisible = false;
    renderMusicPlaylist();
    updateMusicTransportControls();
    updateMusicShareControls();
}

musicLibrarySelect?.addEventListener("change", () => {
    const activeKey = currentMusicTrack?.key;
    activeMusicPlaylistId = musicLibrarySelect.value;
    getActiveMusicPlaylist();
    currentMusicIndex = activeKey ? musicPlaylist.findIndex((track) => track.key === activeKey) : -1;
    musicLibraryView = "playlist";
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
});

musicCreatePlaylistForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    const name = musicNewPlaylistName?.value.trim();
    if (!name) return;
    if (musicLibrary.length >= 30) {
        showToast("Thư viện đã đạt giới hạn 30 playlist.", "error");
        return;
    }
    const playlist = {
        id: `playlist-${crypto.randomUUID()}`,
        name: name.slice(0, 40),
        tracks: [],
    };
    musicLibrary.push(playlist);
    activeMusicPlaylistId = playlist.id;
    musicLibraryView = "playlist";
    if (musicNewPlaylistName) musicNewPlaylistName.value = "";
    saveYouTubePlaylist();
    renderMusicPlaylist();
});

document.querySelectorAll("[data-music-library-view]").forEach((button) => {
    button.addEventListener("click", () => {
        musicLibraryView = button.dataset.musicLibraryView || "playlist";
        renderMusicPlaylist();
    });
});

musicShuffleButton?.addEventListener("click", () => {
    musicShuffle = !musicShuffle;
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
});

musicRepeatButton?.addEventListener("click", () => {
    musicRepeatMode = musicRepeatMode === "off" ? "all" :
        musicRepeatMode === "all" ? "one" : "off";
    saveYouTubePlaylist();
    renderMusicPlaylist();
    updateMusicTransportControls();
});

musicToggleButton?.addEventListener("click", toggleMusicPlayback);
musicMiniToggleButton?.addEventListener("click", toggleMusicPlayback);
musicMiniPreviousButton?.addEventListener("click", () => {
    if (currentMusicIndex > 0) playMusicTrack(currentMusicIndex - 1);
});
musicMiniNextButton?.addEventListener("click", () => playNextMusicTrack(false));
musicMiniExpandButton?.addEventListener("click", () => {
    setMusicMiniVisible(false);
    musicModal?.classList.remove("hidden");
    if (!musicSyncActive) placeMusicPlayerFrame();
});
musicMiniCloseButton?.addEventListener("click", () => {
    musicStopButton?.click();
    setMusicMiniVisible(false);
});
musicMinimizeButton?.addEventListener("click", () => setMusicMiniVisible(true));

for (const range of [musicProgressRange, musicMiniProgress]) {
    range?.addEventListener("input", () => {
        musicSeeking = true;
        const duration = youtubePlayerReady && youtubePlayer ? youtubePlayer.getDuration() || 0 : 0;
        const preview = (Number(range.value) / 1000) * duration;
        if (musicCurrentTime) musicCurrentTime.textContent = formatMusicTime(preview);
    });
    range?.addEventListener("change", () => {
        seekMusicToRange(range);
        musicSeeking = false;
        updateMusicProgress();
    });
}

document.addEventListener("keydown", (event) => {
    if (!currentMusicTrack || (!musicSyncActive && !musicMiniVisible &&
        musicModal?.classList.contains("hidden"))) return;
    const target = event.target;
    if (target instanceof HTMLElement && (
        target.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(target.tagName)
    )) return;
    if (event.code === "Space") {
        event.preventDefault();
        toggleMusicPlayback();
    } else if (event.ctrlKey && event.key === "ArrowLeft") {
        event.preventDefault();
        if (currentMusicIndex > 0) playMusicTrack(currentMusicIndex - 1);
    } else if (event.ctrlKey && event.key === "ArrowRight") {
        event.preventDefault();
        playNextMusicTrack(false);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        if (youtubePlayerReady && youtubePlayer) {
            const delta = event.key === "ArrowLeft" ? -5 : 5;
            const duration = youtubePlayer.getDuration() || 0;
            const position = Math.max(0, Math.min(duration, youtubePlayer.getCurrentTime() + delta));
            youtubePlayer.seekTo(position, true);
            if (musicSyncActive) sendMusicState();
        }
    }
});

if (musicLinkForm) {
    musicLinkForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const url = musicLinkInput.value.trim();
        const name = musicLinkName.value.trim();
        const parsed = parseYouTubeLink(url);
        if (!parsed) {
            alert("Đường dẫn YouTube không hợp lệ.");
            return;
        }
        const trackName = name || parsed.defaultName;
        const index = addMusicTrackToQueue({ ...parsed, name: trackName, sourceUrl: url }, { prepend: true });
        if (index < 0) return;
        musicLibraryView = "playlist";
        renderMusicPlaylist();
        musicLinkInput.value = "";
        musicLinkName.value = "";
        playMusicTrack(index);
    });
}

if (musicSearchForm) {
    musicSearchForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const query = musicSearchInput?.value.trim() || "";
        if (query.length < 2) {
            if (musicSearchStatus) {
                musicSearchStatus.textContent = "Nhập ít nhất 2 ký tự để tìm kiếm.";
                musicSearchStatus.classList.add("error");
            }
            return;
        }

        if (musicSearchSubmit) musicSearchSubmit.disabled = true;
        if (musicSearchStatus) {
            musicSearchStatus.textContent = "Đang tìm video trên YouTube...";
            musicSearchStatus.classList.remove("error");
        }
        try {
            const result = await apiFetch(`/youtube/search?query=${encodeURIComponent(query)}`);
            renderMusicSearchResults(Array.isArray(result.items) ? result.items : []);
            if (musicSearchStatus) {
                musicSearchStatus.textContent = result.items?.length ?
                    `Tìm thấy ${result.items.length} video. Chọn Phát hoặc thêm vào danh sách.` :
                    "Không tìm thấy video phù hợp.";
            }
        } catch (error) {
            if (musicSearchStatus) {
                musicSearchStatus.replaceChildren();
                musicSearchStatus.append(document.createTextNode(
                    error.message || "Không thể tìm video YouTube.",
                ));
                musicSearchStatus.classList.add("error");
                if (error.message?.includes("YOUTUBE_API_KEY")) {
                    const fallbackLink = document.createElement("a");
                    fallbackLink.href = `https://www.youtube.com/results?search_query=${encodeURIComponent(query)}`;
                    fallbackLink.target = "_blank";
                    fallbackLink.rel = "noopener noreferrer";
                    fallbackLink.textContent = " Mở kết quả trên YouTube";
                    musicSearchStatus.append(fallbackLink);
                }
            }
            if (musicSearchResults) musicSearchResults.replaceChildren();
        } finally {
            if (musicSearchSubmit) musicSearchSubmit.disabled = false;
        }
    });
}

if (musicPreviousButton) {
    musicPreviousButton.addEventListener("click", () => {
        if (currentMusicIndex > 0) playMusicTrack(currentMusicIndex - 1);
    });
}

if (musicNextButton) {
    musicNextButton.addEventListener("click", () => {
    playNextMusicTrack(false);
    });
}

if (musicStopButton) {
    musicStopButton.addEventListener("click", () => {
        if (musicSyncActive) {
            stopSharedPlayback();
            return;
        }
        currentMusicIndex = -1;
        currentMusicTrack = null;
        if (youtubePlayerReady && youtubePlayer) youtubePlayer.stopVideo();
        if (musicYouTubeFrame) musicYouTubeFrame.classList.add("hidden");
        if (musicEmbedEmpty) musicEmbedEmpty.classList.remove("hidden");
        if (musicOpenSource) musicOpenSource.classList.add("hidden");
        if (musicTrackName) musicTrackName.textContent = "Chưa chọn bài hát";
        if (musicPlaybackStatus) musicPlaybackStatus.textContent = "Đã dừng phát nhạc.";
        if (musicMiniStatus) musicMiniStatus.textContent = "Đã dừng phát nhạc.";
        if (musicProgressRange) musicProgressRange.value = "0";
        if (musicMiniProgress) musicMiniProgress.value = "0";
        if (musicCurrentTime) musicCurrentTime.textContent = "0:00";
        if (musicDuration) musicDuration.textContent = "0:00";
        renderMusicPlaylist();
        updateMusicTransportControls();
        updateMusicShareControls();
    });
}

const openMusicBtn = document.getElementById("music-open-btn");
if (openMusicBtn) {
    openMusicBtn.addEventListener("click", () => {
        musicMiniVisible = false;
        musicMiniPlayer?.classList.add("hidden");
        if (musicModal) musicModal.classList.remove("hidden");
        if (!musicSyncActive) placeMusicPlayerFrame();
    });
}

const closeMusicBtn = document.getElementById("music-close-btn");
if (closeMusicBtn) {
    closeMusicBtn.addEventListener("click", () => {
        if (musicSyncActive) {
            musicModal?.classList.add("hidden");
        } else if (currentMusicTrack) {
            setMusicMiniVisible(true);
        } else {
            musicModal?.classList.add("hidden");
        }
    });
}

if (musicModal) {
    musicModal.addEventListener("click", (e) => {
        if (e.target !== musicModal) return;
        if (musicSyncActive) {
            musicModal.classList.add("hidden");
        } else if (currentMusicTrack) {
            setMusicMiniVisible(true);
        } else {
            musicModal.classList.add("hidden");
        }
    });
}

// ===== Gộp hai app: ticker giá vàng + bảng giá nhúng (Streamlit 8501) =====
// Chat là "nhà" duy nhất: một địa chỉ, một lần đăng nhập. Chuyển qua lại
// chat/dashboard chỉ ẩn/hiện view — không reload, không đóng WebSocket,
// không mất trạng thái cuộc trò chuyện đang mở.
const goldTicker = document.getElementById("gold-ticker");
const goldTickerValue = document.getElementById("gold-ticker-value");
const goldTickerSource = document.getElementById("gold-ticker-source");
const railChatButton = document.getElementById("rail-chat-btn");
const railGoldDashboardButton = document.getElementById("rail-gold-dashboard-btn");
const goldDashboard = document.getElementById("gold-dashboard");
const goldDashboardFrame = document.getElementById("gold-dashboard-frame");
const goldDashboardLoading = document.getElementById("gold-dashboard-loading");
const goldDashboardBackButton = document.getElementById("gold-dashboard-back-btn");
const goldDashboardReloadButton = document.getElementById("gold-dashboard-reload-btn");
const goldDashboardOpenLink = document.getElementById("gold-dashboard-open-link");
let goldTickerTimer = null;
let goldDashboardLoaded = false;

// Địa chỉ dashboard vàng: ưu tiên GOLD_DASHBOARD_URL do backend cấp qua
// GET /api/config (khi triển khai lên máy chủ, dashboard ở domain riêng).
// Chưa cấu hình (chạy local) thì suy từ hostname hiện tại + cổng 8501
// như trước, chạy cả localhost lẫn máy khác trong LAN.
let configuredGoldDashboardUrl = "";
const goldDashboardConfigPromise = fetch(`${API_URL}/config`)
    .then((response) => (response.ok ? response.json() : null))
    .then((data) => {
        if (data && typeof data.gold_dashboard_url === "string") {
            configuredGoldDashboardUrl = data.gold_dashboard_url.trim().replace(/\/+$/, "");
        }
        if (goldDashboardOpenLink) goldDashboardOpenLink.href = goldDashboardUrl(false);
    })
    .catch(() => { /* Không lấy được cấu hình: giữ logic hostname:8501. */ });

function goldDashboardUrl(embed) {
    if (configuredGoldDashboardUrl) {
        return `${configuredGoldDashboardUrl}/${embed ? "?embed=true" : ""}`;
    }
    const host = location.hostname || "localhost";
    return `${location.protocol}//${host}:8501/${embed ? "?embed=true" : ""}`;
}

function renderGoldTicker(data) {
    if (!goldTickerValue) return;
    if (!data || !data.available || typeof data.price !== "number") {
        goldTickerValue.textContent = "chưa có dữ liệu";
        goldTickerValue.className = "gold-ticker-value is-unavailable";
        if (goldTickerSource) goldTickerSource.textContent = "Yahoo · trễ ~10 phút";
        return;
    }
    const pct = typeof data.change_pct === "number" ? data.change_pct : 0;
    const arrow = pct > 0 ? "▲" : pct < 0 ? "▼" : "■";
    const priceText = data.price.toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });
    const pctText = `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
    goldTickerValue.textContent = `$${priceText}/oz ${arrow} ${pctText}`;
    goldTickerValue.className = `gold-ticker-value${pct > 0 ? " is-up" : pct < 0 ? " is-down" : ""}`;
    const quoteClock = typeof data.quote_time === "string" ? data.quote_time.slice(11, 16) : "";
    if (goldTickerSource) {
        goldTickerSource.textContent = `Yahoo · trễ ~10 phút${quoteClock ? ` · ${quoteClock}` : ""}`;
    }
    if (goldTicker) {
        goldTicker.title = `Giá vàng GC=F · ${data.source || "Yahoo Chart API (trễ ~10 phút)"}`
            + `${quoteClock ? ` · cập nhật ${quoteClock}` : ""} · Bấm để mở bảng giá vàng`;
    }
}

async function refreshGoldTicker() {
    if (!accessToken || chatScreen.classList.contains("hidden")) return;
    try {
        renderGoldTicker(await apiFetch("/gold/ticker"));
    } catch {
        // Lỗi mạng/401 (apiFetch đã tự đăng xuất nếu hết phiên): hiện mờ, không vỡ layout.
        if (accessToken) renderGoldTicker(null);
    }
}

function startGoldTicker() {
    stopGoldTicker();
    refreshGoldTicker();
    goldTickerTimer = setInterval(refreshGoldTicker, 60000);
}

function stopGoldTicker() {
    if (goldTickerTimer) clearInterval(goldTickerTimer);
    goldTickerTimer = null;
}

async function openGoldDashboard() {
    if (!goldDashboard) return;
    hideFeedPanel();
    goldDashboard.classList.remove("hidden");
    railGoldDashboardButton?.classList.add("active");
    railChatButton?.classList.remove("active");
    if (!goldDashboardLoaded && goldDashboardFrame) {
        // Lazy: chỉ tải Streamlit khi người dùng mở bảng giá lần đầu.
        // Chờ cấu hình /api/config để dùng đúng domain khi đã triển khai.
        goldDashboardLoading?.classList.remove("hidden");
        await goldDashboardConfigPromise;
        if (!goldDashboardLoaded) {
            goldDashboardFrame.src = goldDashboardUrl(true);
            goldDashboardLoaded = true;
        }
    }
}

function closeGoldDashboard() {
    goldDashboard?.classList.add("hidden");
    railGoldDashboardButton?.classList.remove("active");
    // Bảng tin đang mở thì rail Bảng tin giữ trạng thái active.
    if (document.getElementById("feed-panel")?.classList.contains("hidden") !== false) {
        railChatButton?.classList.add("active");
    }
}

if (goldDashboardOpenLink) goldDashboardOpenLink.href = goldDashboardUrl(false);
goldTicker?.addEventListener("click", openGoldDashboard);
railGoldDashboardButton?.addEventListener("click", openGoldDashboard);
railChatButton?.addEventListener("click", () => { closeFeed(); closeGoldDashboard(); });
goldDashboardBackButton?.addEventListener("click", closeGoldDashboard);
goldDashboardReloadButton?.addEventListener("click", async () => {
    if (!goldDashboardFrame) return;
    goldDashboardLoading?.classList.remove("hidden");
    await goldDashboardConfigPromise;
    goldDashboardFrame.src = goldDashboardUrl(true);
    goldDashboardLoaded = true;
});
goldDashboardFrame?.addEventListener("load", () => {
    goldDashboardLoading?.classList.add("hidden");
});

// ===== Phòng vàng tự sống: toast tín hiệu mới + bảng xếp hạng dự đoán =====
const goldSignalToast = document.getElementById("gold-signal-toast");
const goldSignalToastTitle = document.getElementById("gold-signal-toast-title");
const railLeaderboardButton = document.getElementById("rail-leaderboard-btn");
const leaderboardModal = document.getElementById("leaderboard-modal");
const leaderboardList = document.getElementById("leaderboard-list");
const leaderboardCloseButton = document.getElementById("leaderboard-close-btn");
const leaderboardGotoRoomButton = document.getElementById("leaderboard-goto-room-btn");
let goldSignalToastTimer = null;

function hideGoldSignalToast() {
    if (goldSignalToastTimer) clearTimeout(goldSignalToastTimer);
    goldSignalToastTimer = null;
    goldSignalToast?.classList.add("hidden");
    goldSignalToast?.classList.remove("show");
}

function showGoldSignalToast(title) {
    if (!goldSignalToast || currentRoom === GOLD_ROOM_ID) return;
    if (goldSignalToastTitle) {
        goldSignalToastTitle.textContent = title || "Tín hiệu giá vàng mới";
    }
    goldSignalToast.classList.remove("hidden");
    // Ép reflow để hiệu ứng trượt vào chạy lại kể cả khi toast đang hiện.
    void goldSignalToast.offsetWidth;
    goldSignalToast.classList.add("show");
    if (goldSignalToastTimer) clearTimeout(goldSignalToastTimer);
    goldSignalToastTimer = setTimeout(hideGoldSignalToast, 9000);
}

goldSignalToast?.addEventListener("click", () => {
    hideGoldSignalToast();
    closeGoldDashboard();
    switchGoldRoom();
});

function renderLeaderboard(rows) {
    if (!leaderboardList) return;
    leaderboardList.replaceChildren();
    if (!rows.length) {
        const empty = document.createElement("p");
        empty.className = "leaderboard-empty";
        empty.textContent = "Chưa ai có điểm. Hãy vào phòng Tín hiệu giá vàng bỏ phiếu dự đoán phiên tới để mở bảng!";
        leaderboardList.append(empty);
        return;
    }
    const medals = ["🥇", "🥈", "🥉"];
    for (const row of rows) {
        const item = document.createElement("div");
        item.className = `leaderboard-row${row.username === currentUsername ? " is-me" : ""}`;
        const rank = document.createElement("span");
        rank.className = "leaderboard-rank";
        rank.textContent = medals[row.rank - 1] || `#${row.rank}`;
        const name = document.createElement("span");
        name.className = "leaderboard-name";
        name.textContent = row.username === currentUsername ? `${row.username} (bạn)` : row.username;
        const stats = document.createElement("span");
        stats.className = "leaderboard-stats";
        stats.textContent = `đúng ${row.correct}/${row.total} · ${row.accuracy_pct}%`;
        const points = document.createElement("strong");
        points.className = "leaderboard-points";
        points.textContent = `${row.points} điểm`;
        item.append(rank, name, stats, points);
        leaderboardList.append(item);
    }
}

async function openLeaderboard() {
    if (!leaderboardModal) return;
    leaderboardModal.classList.remove("hidden");
    if (leaderboardList) {
        leaderboardList.replaceChildren();
        const loading = document.createElement("p");
        loading.className = "leaderboard-empty";
        loading.textContent = "Đang tải bảng xếp hạng…";
        leaderboardList.append(loading);
    }
    try {
        const data = await apiFetch("/gold/leaderboard");
        renderLeaderboard(Array.isArray(data.leaderboard) ? data.leaderboard : []);
    } catch (error) {
        if (leaderboardList) {
            leaderboardList.replaceChildren();
            const failed = document.createElement("p");
            failed.className = "leaderboard-empty";
            failed.textContent = error.message || "Không tải được bảng xếp hạng.";
            leaderboardList.append(failed);
        }
    }
}

railLeaderboardButton?.addEventListener("click", openLeaderboard);
leaderboardCloseButton?.addEventListener("click", () => leaderboardModal?.classList.add("hidden"));
leaderboardModal?.addEventListener("click", (event) => {
    if (event.target === leaderboardModal) leaderboardModal.classList.add("hidden");
});
leaderboardGotoRoomButton?.addEventListener("click", () => {
    leaderboardModal?.classList.add("hidden");
    hideGoldSignalToast();
    closeGoldDashboard();
    switchGoldRoom();
});

// Kiểm tra phiên đăng nhập hiện tại khi khởi chạy ứng dụng
if (accessToken) {
    apiFetch("/me").then(user => {
        setAuthenticated(user.username, accessToken, user.is_admin);
    }).catch((error) => {
        // Chỉ xóa phiên khi token thật sự hỏng/hết hạn; lỗi mạng tạm thời
        // thì giữ token, hiện màn đăng nhập để người dùng thử lại.
        const message = String(error?.message || "");
        if (/hết hạn|không hợp lệ|không còn tồn tại|đăng nhập lại/i.test(message)) {
            signOut(false);
        } else {
            showLogin();
            setAuthMessage("Không kết nối được tới máy chủ. Bạn kiểm tra mạng rồi thử lại nhé.");
        }
    });
} else {
    showLogin();
}
// ============================================================
// CẢM XÚC kiểu Facebook — dùng chung Bảng tin + Story
// ============================================================
const REACTIONS = [
    { type: "like", emoji: "👍", label: "Thích", color: "#0ea5e9" },
    { type: "love", emoji: "❤️", label: "Yêu", color: "#ff6b5e" },
    { type: "care", emoji: "🥰", label: "Thương", color: "#f59e0b" },
    { type: "haha", emoji: "😆", label: "Haha", color: "#eab308" },
    { type: "wow", emoji: "😮", label: "Wow", color: "#eab308" },
    { type: "sad", emoji: "😢", label: "Buồn", color: "#38bdf8" },
    { type: "angry", emoji: "😡", label: "Phẫn nộ", color: "#f97316" },
];
const REACTION_BY_TYPE = Object.fromEntries(REACTIONS.map((item) => [item.type, item]));

function reactionTopEmojis(post) {
    const top = Array.isArray(post.reactions_top) && post.reactions_top.length
        ? post.reactions_top
        : Object.entries(post.reaction_counts || {})
            .sort((a, b) => b[1] - a[1]).slice(0, 3).map(([type]) => type);
    return top.map((type) => REACTION_BY_TYPE[type]?.emoji || "").join("");
}

// ============================================================
// STORY 24 GIỜ — chụp/chọn ảnh đăng story, xem toàn màn hình
// ============================================================
const storyBar = document.getElementById("story-bar");
const storyComposerModal = document.getElementById("story-composer-modal");
const storyComposerChoices = document.getElementById("story-composer-choices");
const storyTakePhotoButton = document.getElementById("story-take-photo-btn");
const storyPickPhotoButton = document.getElementById("story-pick-photo-btn");
const storyFileInput = document.getElementById("story-file-input");
const storyCameraPreview = document.getElementById("story-camera-preview");
const storyPhotoPreview = document.getElementById("story-photo-preview");
const storyCanvas = document.getElementById("story-canvas");
const storyCaptionInput = document.getElementById("story-caption-input");
const storyComposerStatus = document.getElementById("story-composer-status");
const storyComposerCancelButton = document.getElementById("story-composer-cancel-btn");
const storyRetakeButton = document.getElementById("story-retake-btn");
const storyCaptureButton = document.getElementById("story-capture-btn");
const storyPostButton = document.getElementById("story-post-btn");
const storyViewer = document.getElementById("story-viewer");
const storyProgress = document.getElementById("story-progress");
const storyViewerAvatar = document.getElementById("story-viewer-avatar");
const storyViewerName = document.getElementById("story-viewer-name");
const storyViewerTime = document.getElementById("story-viewer-time");
const storyViewerViews = document.getElementById("story-viewer-views");
const storyViewerDeleteButton = document.getElementById("story-viewer-delete-btn");
const storyViewerCloseButton = document.getElementById("story-viewer-close-btn");
const storyViewerImage = document.getElementById("story-viewer-image");
const storyViewerCaption = document.getElementById("story-viewer-caption");
const storyReactionBar = document.getElementById("story-reaction-bar");
const storyReactionSummary = document.getElementById("story-reaction-summary");
const STORY_VIEW_MS = 5000;
const STORY_MAX_IMAGE_BYTES = 1400 * 1024;

let storyGroups = [];
let storyReloadTimer = null;
const storyImageUrls = new Map();
let storyComposerStream = null;
let storyComposerBlob = null;
let storyComposerPreviewUrl = "";
const storyViewerState = {
    groupIndex: -1,
    storyIndex: -1,
    rafId: 0,
    startedAt: 0,
    elapsedBeforePause: 0,
    paused: false,
    pressStartedAt: 0,
};

function storyTimeAgo(isoTime) {
    const then = Date.parse(isoTime || "");
    if (!Number.isFinite(then)) return "";
    const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
    if (seconds < 60) return "vừa xong";
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} phút trước`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} giờ trước`;
    return `${Math.floor(hours / 24)} ngày trước`;
}

async function loadStories() {
    if (!currentUsername || !accessToken || !storyBar) return;
    try {
        const data = await apiFetch("/stories");
        storyGroups = Array.isArray(data.groups) ? data.groups : [];
        renderStoryBar();
    } catch (error) {
        console.error("Không thể tải story:", error);
    }
}

function scheduleStoryReload() {
    if (storyReloadTimer) clearTimeout(storyReloadTimer);
    storyReloadTimer = setTimeout(() => {
        storyReloadTimer = null;
        loadStories();
    }, 400);
}

function renderStoryBar() {
    if (!storyBar) return;
    storyBar.replaceChildren();
    const ownGroup = storyGroups.find((group) => group.is_me) || null;
    const ordered = [
        ownGroup || { username: currentUsername, avatar_url: "", is_me: true, has_unseen: false, stories: [] },
        ...storyGroups.filter((group) => !group.is_me),
    ];
    ordered.forEach((group) => {
        const item = document.createElement("div");
        item.className = `story-bar-item${group.has_unseen ? " has-unseen" : ""}`;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "story-bar-item";
        button.style.width = "auto";
        button.title = group.is_me
            ? (group.stories.length ? "Xem story của bạn" : "Đăng story")
            : `Xem story của ${group.username}`;
        button.setAttribute("aria-label", button.title);
        const ring = document.createElement("span");
        ring.className = `story-ring${group.stories.length && !group.has_unseen ? " seen" : ""}`;
        if (group.avatar_url) {
            const avatar = document.createElement("img");
            avatar.alt = "";
            setAvatarImage(avatar, group.avatar_url);
            ring.append(avatar);
        } else {
            const initial = document.createElement("span");
            initial.className = "story-avatar-initial";
            initial.textContent = (group.username || "?").charAt(0).toUpperCase();
            ring.append(initial);
        }
        if (group.is_me) {
            const badge = document.createElement("span");
            badge.className = "story-add-badge";
            badge.textContent = "+";
            badge.title = "Đăng story";
            badge.addEventListener("click", (event) => {
                event.stopPropagation();
                openStoryComposer();
            });
            ring.append(badge);
        }
        const name = document.createElement("span");
        name.className = "story-bar-name";
        name.textContent = group.is_me ? "Story của bạn" : group.username;
        button.append(ring, name);
        button.addEventListener("click", () => {
            if (group.is_me && !group.stories.length) {
                openStoryComposer();
                return;
            }
            openStoryViewer(group.username);
        });
        item.append(button);
        storyBar.append(item);
    });
}

async function storyImageObjectUrl(story) {
    if (storyImageUrls.has(story.id)) return storyImageUrls.get(story.id);
    const response = await fetch(`${API_URL}/stories/${encodeURIComponent(story.id)}/image`, {
        headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!response.ok) throw new Error("Không thể tải ảnh story.");
    const url = URL.createObjectURL(await response.blob());
    storyImageUrls.set(story.id, url);
    return url;
}

// ---------- Đăng story ----------
function setStoryComposerStatus(message) {
    if (storyComposerStatus) storyComposerStatus.textContent = message || "";
}

function stopStoryCamera() {
    storyComposerStream?.getTracks().forEach((track) => track.stop());
    storyComposerStream = null;
    if (storyCameraPreview) storyCameraPreview.srcObject = null;
}

function resetStoryComposer() {
    stopStoryCamera();
    storyComposerBlob = null;
    if (storyComposerPreviewUrl) URL.revokeObjectURL(storyComposerPreviewUrl);
    storyComposerPreviewUrl = "";
    if (storyPhotoPreview) {
        storyPhotoPreview.removeAttribute("src");
        storyPhotoPreview.classList.add("hidden");
    }
    storyCameraPreview?.classList.add("hidden");
    storyComposerChoices?.classList.remove("hidden");
    storyCaptionInput?.classList.add("hidden");
    if (storyCaptionInput) storyCaptionInput.value = "";
    storyCaptureButton?.classList.add("hidden");
    storyRetakeButton?.classList.add("hidden");
    storyPostButton?.classList.add("hidden");
    if (storyPostButton) storyPostButton.disabled = false;
    if (storyFileInput) storyFileInput.value = "";
    setStoryComposerStatus("");
}

function openStoryComposer() {
    if (!storyComposerModal) return;
    resetStoryComposer();
    storyComposerModal.classList.remove("hidden");
}

function closeStoryComposer() {
    resetStoryComposer();
    storyComposerModal?.classList.add("hidden");
}

function showStoryPreview(blob) {
    storyComposerBlob = blob;
    if (storyComposerPreviewUrl) URL.revokeObjectURL(storyComposerPreviewUrl);
    storyComposerPreviewUrl = URL.createObjectURL(blob);
    stopStoryCamera();
    storyCameraPreview?.classList.add("hidden");
    storyComposerChoices?.classList.add("hidden");
    if (storyPhotoPreview) {
        storyPhotoPreview.src = storyComposerPreviewUrl;
        storyPhotoPreview.classList.remove("hidden");
    }
    storyCaptionInput?.classList.remove("hidden");
    storyCaptureButton?.classList.add("hidden");
    storyRetakeButton?.classList.remove("hidden");
    storyPostButton?.classList.remove("hidden");
    setStoryComposerStatus("");
}

async function compressStoryImage(source, sourceWidth, sourceHeight) {
    // Nén phía client: cạnh dài tối đa 1280, JPEG, hạ chất lượng dần
    // cho tới khi dưới giới hạn máy chủ 1,5 MB.
    let scale = Math.min(1, 1280 / Math.max(sourceWidth, sourceHeight));
    for (let attempt = 0; attempt < 5; attempt += 1) {
        const width = Math.max(1, Math.round(sourceWidth * scale));
        const height = Math.max(1, Math.round(sourceHeight * scale));
        storyCanvas.width = width;
        storyCanvas.height = height;
        const context = storyCanvas.getContext("2d");
        if (!context) throw new Error("Không thể xử lý ảnh trên trình duyệt này.");
        context.drawImage(source, 0, 0, width, height);
        const quality = Math.max(0.5, 0.85 - attempt * 0.1);
        const blob = await new Promise((resolve) => storyCanvas.toBlob(resolve, "image/jpeg", quality));
        if (!blob) throw new Error("Không thể tạo ảnh story. Vui lòng thử lại.");
        if (blob.size <= STORY_MAX_IMAGE_BYTES) return blob;
        scale *= 0.75;
    }
    throw new Error("Ảnh quá lớn. Hãy chọn ảnh nhỏ hơn.");
}

async function startStoryCamera() {
    if (!navigator.mediaDevices?.getUserMedia) {
        showToast("Trình duyệt không hỗ trợ camera hoặc trang chưa được mở qua HTTPS.", "error");
        return;
    }
    try {
        storyComposerStream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "environment" },
            audio: false,
        });
        storyCameraPreview.srcObject = storyComposerStream;
        await storyCameraPreview.play();
        storyComposerChoices?.classList.add("hidden");
        storyPhotoPreview?.classList.add("hidden");
        storyCaptionInput?.classList.add("hidden");
        storyPostButton?.classList.add("hidden");
        storyRetakeButton?.classList.add("hidden");
        storyCameraPreview.classList.remove("hidden");
        storyCaptureButton?.classList.remove("hidden");
        setStoryComposerStatus("");
    } catch (error) {
        stopStoryCamera();
        showToast("Không thể mở camera. Hãy kiểm tra quyền truy cập camera và thử lại.", "error");
    }
}

storyTakePhotoButton?.addEventListener("click", startStoryCamera);
storyPickPhotoButton?.addEventListener("click", () => storyFileInput?.click());
storyFileInput?.addEventListener("change", async () => {
    const file = storyFileInput.files?.[0];
    if (!file) return;
    setStoryComposerStatus("Đang xử lý ảnh...");
    try {
        const bitmap = await createImageBitmap(file);
        const blob = await compressStoryImage(bitmap, bitmap.width, bitmap.height);
        bitmap.close?.();
        showStoryPreview(blob);
    } catch (error) {
        setStoryComposerStatus("");
        showToast(error.message || "Không thể đọc ảnh đã chọn.", "error");
    }
});
storyCaptureButton?.addEventListener("click", async () => {
    if (!storyCameraPreview?.videoWidth) {
        showToast("Camera chưa sẵn sàng. Vui lòng thử lại.", "error");
        return;
    }
    try {
        const blob = await compressStoryImage(
            storyCameraPreview,
            storyCameraPreview.videoWidth,
            storyCameraPreview.videoHeight,
        );
        showStoryPreview(blob);
    } catch (error) {
        showToast(error.message || "Không thể chụp ảnh. Vui lòng thử lại.", "error");
    }
});
storyRetakeButton?.addEventListener("click", () => {
    resetStoryComposer();
});
storyComposerCancelButton?.addEventListener("click", closeStoryComposer);
storyComposerModal?.addEventListener("click", (event) => {
    if (event.target === storyComposerModal) closeStoryComposer();
});
storyPostButton?.addEventListener("click", async () => {
    if (!storyComposerBlob) return;
    storyPostButton.disabled = true;
    setStoryComposerStatus("Đang đăng story...");
    try {
        const formData = new FormData();
        formData.append("file", new File([storyComposerBlob], `story-${Date.now()}.jpg`, { type: "image/jpeg" }));
        formData.append("caption", (storyCaptionInput?.value || "").trim());
        await apiFetch("/stories", { method: "POST", body: formData });
        closeStoryComposer();
        showToast("Đã đăng story. Story sẽ tự hết hạn sau 24 giờ.");
        await loadStories();
    } catch (error) {
        setStoryComposerStatus("");
        showToast(error.message || "Không thể đăng story.", "error");
    } finally {
        if (storyPostButton) storyPostButton.disabled = false;
    }
});

// ---------- Xem story ----------
function currentStoryGroup() {
    return storyGroups[storyViewerState.groupIndex] || null;
}

function currentStory() {
    return currentStoryGroup()?.stories?.[storyViewerState.storyIndex] || null;
}

function stopStoryProgress() {
    if (storyViewerState.rafId) cancelAnimationFrame(storyViewerState.rafId);
    storyViewerState.rafId = 0;
}

function renderStoryProgress(elapsedMs) {
    const group = currentStoryGroup();
    if (!group || !storyProgress) return;
    storyProgress.replaceChildren();
    group.stories.forEach((story, index) => {
        const segment = document.createElement("span");
        segment.className = "story-progress-segment";
        const fill = document.createElement("span");
        fill.className = "story-progress-fill";
        fill.style.display = "block";
        if (index < storyViewerState.storyIndex) fill.style.width = "100%";
        else if (index === storyViewerState.storyIndex) {
            fill.style.width = `${Math.min(100, (elapsedMs / STORY_VIEW_MS) * 100)}%`;
        }
        segment.append(fill);
        storyProgress.append(segment);
    });
}

function tickStoryProgress() {
    if (storyViewerState.paused) return;
    const elapsed = storyViewerState.elapsedBeforePause + (performance.now() - storyViewerState.startedAt);
    renderStoryProgress(elapsed);
    if (elapsed >= STORY_VIEW_MS) {
        advanceStory(1);
        return;
    }
    storyViewerState.rafId = requestAnimationFrame(tickStoryProgress);
}

function startStoryTimer() {
    stopStoryProgress();
    storyViewerState.elapsedBeforePause = 0;
    storyViewerState.startedAt = performance.now();
    storyViewerState.paused = false;
    storyViewerState.rafId = requestAnimationFrame(tickStoryProgress);
}

function pauseStoryTimer() {
    if (storyViewerState.paused) return;
    storyViewerState.elapsedBeforePause += performance.now() - storyViewerState.startedAt;
    storyViewerState.paused = true;
    stopStoryProgress();
    renderStoryProgress(storyViewerState.elapsedBeforePause);
}

function resumeStoryTimer() {
    if (!storyViewerState.paused) return;
    storyViewerState.paused = false;
    storyViewerState.startedAt = performance.now();
    storyViewerState.rafId = requestAnimationFrame(tickStoryProgress);
}

async function showCurrentStory() {
    const group = currentStoryGroup();
    const story = currentStory();
    if (!group || !story) {
        closeStoryViewer();
        return;
    }
    if (storyViewerName) storyViewerName.textContent = group.is_me ? "Story của bạn" : group.username;
    if (storyViewerTime) storyViewerTime.textContent = storyTimeAgo(story.created_at);
    if (storyViewerAvatar) {
        if (group.avatar_url) {
            storyViewerAvatar.classList.remove("hidden");
            setAvatarImage(storyViewerAvatar, group.avatar_url);
        } else {
            storyViewerAvatar.classList.add("hidden");
            let initial = document.getElementById("story-viewer-avatar-initial");
            if (!initial) {
                initial = document.createElement("span");
                initial.id = "story-viewer-avatar-initial";
                initial.className = "story-viewer-avatar-initial";
                storyViewerAvatar.after(initial);
            }
            initial.textContent = (group.username || "?").charAt(0).toUpperCase();
            initial.classList.remove("hidden");
        }
        if (group.avatar_url) {
            document.getElementById("story-viewer-avatar-initial")?.classList.add("hidden");
        }
    }
    if (group.is_me) {
        // Lượt xem có thể đã tăng từ lúc tải thanh story: hỏi lại máy chủ.
        apiFetch(`/stories/${encodeURIComponent(story.id)}`)
            .then((data) => {
                if (currentStory()?.id !== story.id) return;
                story.view_count = data.story?.view_count ?? story.view_count;
                if (storyViewerViews && typeof story.view_count === "number") {
                    storyViewerViews.textContent = `👁 ${story.view_count} lượt xem`;
                    storyViewerViews.classList.remove("hidden");
                }
            })
            .catch(() => { /* giữ số đã có */ });
    }
    if (storyViewerViews) {
        const showViews = group.is_me && typeof story.view_count === "number";
        storyViewerViews.classList.toggle("hidden", !showViews);
        if (showViews) storyViewerViews.textContent = `👁 ${story.view_count} lượt xem`;
    }
    storyViewerDeleteButton?.classList.toggle("hidden", !group.is_me);
    if (storyViewerCaption) {
        storyViewerCaption.textContent = story.caption || "";
        storyViewerCaption.classList.toggle("hidden", !story.caption);
    }
    renderStoryReactions(group, story);
    renderStoryProgress(0);
    startStoryTimer();
    try {
        const url = await storyImageObjectUrl(story);
        if (currentStory()?.id === story.id && storyViewerImage) storyViewerImage.src = url;
    } catch (error) {
        console.error("Không thể tải ảnh story:", error);
        showToast("Không thể tải ảnh story.", "error");
    }
    if (!group.is_me && !story.seen) {
        story.seen = true;
        group.has_unseen = group.stories.some((item) => !item.seen);
        renderStoryBar();
        apiFetch(`/stories/${encodeURIComponent(story.id)}/view`, { method: "POST" })
            .catch((error) => console.error("Không thể ghi nhận lượt xem story:", error));
    }
}

function renderStoryReactions(group, story) {
    if (!storyReactionBar || !storyReactionSummary) return;
    storyReactionBar.replaceChildren();
    storyReactionSummary.replaceChildren();
    if (group.is_me) {
        storyReactionBar.classList.add("hidden");
        const count = story.reaction_count || 0;
        storyReactionSummary.classList.toggle("hidden", !count);
        if (count) {
            storyReactionSummary.textContent = `${reactionTopEmojis(story)} ${count} cảm xúc`;
        }
        return;
    }
    storyReactionSummary.classList.add("hidden");
    storyReactionBar.classList.remove("hidden");
    for (const reaction of REACTIONS) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `story-reaction-btn${story.my_reaction === reaction.type ? " selected" : ""}`;
        button.textContent = reaction.emoji;
        button.title = reaction.label;
        button.setAttribute("aria-label", reaction.label);
        button.addEventListener("click", (event) => {
            event.stopPropagation();
            reactToStory(story, reaction, button);
        });
        storyReactionBar.append(button);
    }
}

async function reactToStory(story, reaction, button) {
    const fly = document.createElement("span");
    fly.className = "story-reaction-fly";
    fly.textContent = reaction.emoji;
    button.append(fly);
    setTimeout(() => fly.remove(), 900);
    try {
        const data = await apiFetch(`/stories/${encodeURIComponent(story.id)}/reaction`, {
            method: "POST",
            body: JSON.stringify({ reaction: reaction.type }),
        });
        story.my_reaction = data.my_reaction || null;
        story.reaction_count = data.reaction_count;
        story.reaction_counts = data.reaction_counts;
        story.reactions_top = data.reactions_top;
        const group = currentStoryGroup();
        if (group && currentStory()?.id === story.id) renderStoryReactions(group, story);
    } catch (error) {
        showToast(error.message || "Không thể thả cảm xúc.", "error");
    }
}

function handleStoryReactionRealtime(data) {
    for (const group of storyGroups) {
        const story = group.stories.find((item) => item.id === data.story_id);
        if (!story) continue;
        story.reaction_count = data.reaction_count;
        story.reaction_counts = data.reaction_counts;
        story.reactions_top = data.reactions_top;
        if (currentStory()?.id === story.id) renderStoryReactions(group, story);
    }
}

function openStoryViewer(username) {
    const groupIndex = storyGroups.findIndex((group) => group.username === username);
    if (groupIndex < 0 || !storyGroups[groupIndex].stories.length) return;
    storyViewerState.groupIndex = groupIndex;
    const firstUnseen = storyGroups[groupIndex].stories.findIndex((story) => !story.seen);
    storyViewerState.storyIndex = firstUnseen >= 0 ? firstUnseen : 0;
    storyViewer?.classList.remove("hidden");
    showCurrentStory();
}

function closeStoryViewer() {
    stopStoryProgress();
    storyViewerState.groupIndex = -1;
    storyViewerState.storyIndex = -1;
    storyViewerState.paused = false;
    storyViewer?.classList.add("hidden");
    if (storyViewerImage) storyViewerImage.removeAttribute("src");
}

function advanceStory(direction) {
    const group = currentStoryGroup();
    if (!group) {
        closeStoryViewer();
        return;
    }
    const nextIndex = storyViewerState.storyIndex + direction;
    if (nextIndex >= 0 && nextIndex < group.stories.length) {
        storyViewerState.storyIndex = nextIndex;
        showCurrentStory();
        return;
    }
    // Hết story của người này: chuyển sang người kế tiếp/trước đó còn story.
    let nextGroup = storyViewerState.groupIndex + direction;
    while (nextGroup >= 0 && nextGroup < storyGroups.length && !storyGroups[nextGroup].stories.length) {
        nextGroup += direction;
    }
    if (nextGroup < 0 || nextGroup >= storyGroups.length) {
        closeStoryViewer();
        return;
    }
    storyViewerState.groupIndex = nextGroup;
    storyViewerState.storyIndex = direction > 0 ? 0 : storyGroups[nextGroup].stories.length - 1;
    showCurrentStory();
}

function bindStoryZone(element, direction) {
    if (!element) return;
    element.addEventListener("pointerdown", (event) => {
        event.preventDefault();
        storyViewerState.pressStartedAt = performance.now();
        pauseStoryTimer();
    });
    element.addEventListener("pointerup", (event) => {
        event.preventDefault();
        const heldMs = performance.now() - storyViewerState.pressStartedAt;
        if (heldMs < 250) advanceStory(direction);
        else resumeStoryTimer();
    });
    element.addEventListener("pointerleave", () => {
        if (storyViewerState.paused) resumeStoryTimer();
    });
}
bindStoryZone(document.getElementById("story-viewer-prev"), -1);
bindStoryZone(document.getElementById("story-viewer-next"), 1);
storyViewerCloseButton?.addEventListener("click", closeStoryViewer);
storyViewerDeleteButton?.addEventListener("click", async () => {
    const story = currentStory();
    if (!story) return;
    pauseStoryTimer();
    if (!window.confirm("Xóa story này? Mọi người sẽ không xem được nữa.")) {
        resumeStoryTimer();
        return;
    }
    try {
        await apiFetch(`/stories/${encodeURIComponent(story.id)}`, { method: "DELETE" });
        const cachedUrl = storyImageUrls.get(story.id);
        if (cachedUrl) {
            URL.revokeObjectURL(cachedUrl);
            storyImageUrls.delete(story.id);
        }
        showToast("Đã xóa story.");
        const group = currentStoryGroup();
        const deletedIndex = storyViewerState.storyIndex;
        await loadStories();
        const refreshedIndex = storyGroups.findIndex((item) => item.username === group?.username);
        if (refreshedIndex < 0 || !storyGroups[refreshedIndex].stories.length) {
            closeStoryViewer();
            return;
        }
        storyViewerState.groupIndex = refreshedIndex;
        storyViewerState.storyIndex = Math.min(deletedIndex, storyGroups[refreshedIndex].stories.length - 1);
        showCurrentStory();
    } catch (error) {
        showToast(error.message || "Không thể xóa story.", "error");
        resumeStoryTimer();
    }
});
document.addEventListener("keydown", (event) => {
    if (!storyViewer || storyViewer.classList.contains("hidden")) return;
    if (event.key === "Escape") closeStoryViewer();
    else if (event.key === "ArrowRight") advanceStory(1);
    else if (event.key === "ArrowLeft") advanceStory(-1);
});

function resetStoryState() {
    if (storyReloadTimer) clearTimeout(storyReloadTimer);
    storyReloadTimer = null;
    closeStoryViewer();
    closeStoryComposer();
    storyGroups = [];
    storyImageUrls.forEach((url) => URL.revokeObjectURL(url));
    storyImageUrls.clear();
    storyBar?.replaceChildren();
}

// ============================================================
// BẢNG TIN — bài đăng lâu dài kiểu Facebook/TikTok
// Riêng với story 24 giờ: bài không hết hạn, có thích/bình luận,
// phân trang cursor khi cuộn, realtime nhẹ qua inbox (chỉ cập nhật
// khi đang mở bảng tin, không toast làm phiền).
// ============================================================
const feedPanel = document.getElementById("feed-panel");
const feedScroll = document.getElementById("feed-scroll");
const feedList = document.getElementById("feed-list");
const feedEmpty = document.getElementById("feed-empty");
const feedLoading = document.getElementById("feed-loading");
const feedSentinel = document.getElementById("feed-sentinel");
const feedNewPostsButton = document.getElementById("feed-new-posts-btn");
const railFeedButton = document.getElementById("rail-feed-btn");
const railFeedBadge = document.getElementById("rail-feed-badge");
const feedBackButton = document.getElementById("feed-back-btn");
const feedRefreshButton = document.getElementById("feed-refresh-btn");
const feedComposerAvatar = document.getElementById("feed-composer-avatar");
const feedComposerText = document.getElementById("feed-composer-text");
const feedComposerPreviewWrap = document.getElementById("feed-composer-preview-wrap");
const feedComposerPreview = document.getElementById("feed-composer-preview");
const feedComposerRemovePhotoButton = document.getElementById("feed-composer-remove-photo-btn");
const feedCameraPreview = document.getElementById("feed-camera-preview");
const feedComposerStatus = document.getElementById("feed-composer-status");
const feedAddPhotoButton = document.getElementById("feed-add-photo-btn");
const feedTakePhotoButton = document.getElementById("feed-take-photo-btn");
const feedCaptureButton = document.getElementById("feed-capture-btn");
const feedCameraCancelButton = document.getElementById("feed-camera-cancel-btn");
const feedFileInput = document.getElementById("feed-file-input");
const feedPostButton = document.getElementById("feed-post-btn");
const feedLightbox = document.getElementById("feed-lightbox");
const feedLightboxImage = document.getElementById("feed-lightbox-image");
const feedLightboxCloseButton = document.getElementById("feed-lightbox-close-btn");
const FEED_PAGE_SIZE = 10;

let feedLoadedOnce = false;
let feedNextCursor = null;
let feedLoadingPage = false;
let feedPendingNewPosts = 0;
const feedEntries = new Map(); // post_id -> { post, card, ...tham chiếu DOM }
const feedImageUrls = new Map();
let feedComposerBlob = null;
let feedComposerVideoBlob = null;
let feedComposerPosterBlob = null;
let feedComposerVideoDuration = 0;
let feedComposerPreviewUrl = "";
let feedComposerStream = null;
let feedPosting = false;

function isFeedOpen() {
    return Boolean(feedPanel && !feedPanel.classList.contains("hidden"));
}

function hideFeedPanel() {
    feedPanel?.classList.add("hidden");
    railFeedButton?.classList.remove("active");
    stopFeedCamera();
}

function closeFeed() {
    hideFeedPanel();
}

function openFeed() {
    if (!feedPanel || !currentUsername) return;
    // Bảng tin thay khung chat/bảng giá trong cùng một nhà.
    document.getElementById("gold-dashboard")?.classList.add("hidden");
    document.getElementById("rail-gold-dashboard-btn")?.classList.remove("active");
    document.getElementById("rail-chat-btn")?.classList.remove("active");
    document.getElementById("profile-panel")?.classList.add("hidden");
    feedPanel.classList.remove("hidden");
    railFeedButton?.classList.add("active");
    railFeedBadge?.classList.add("hidden");
    updateFeedComposerAvatar();
    updateFeedNewPostsButton();
    if (!feedLoadedOnce) loadFeed(true);
}

function updateFeedNewPostsButton() {
    if (!feedNewPostsButton) return;
    const show = feedPendingNewPosts > 0 && isFeedOpen();
    feedNewPostsButton.classList.toggle("hidden", !show);
    if (show) {
        feedNewPostsButton.textContent = feedPendingNewPosts === 1
            ? "Có bài mới"
            : `Có ${feedPendingNewPosts} bài mới`;
    }
}

function updateFeedComposerAvatar() {
    if (!feedComposerAvatar) return;
    if (myAvatarUrl) {
        setAvatarImage(feedComposerAvatar, myAvatarUrl);
        return;
    }
    // Chưa có ảnh đại diện: vẽ chữ cái đầu (không phụ thuộc placeholder ngoài mạng).
    const initial = (currentUsername || "?").charAt(0).toUpperCase();
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 44 44"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#38bdf8"/><stop offset="1" stop-color="#0284c7"/></linearGradient></defs><rect width="44" height="44" fill="url(#g)"/><text x="22" y="29" font-family="Arial, sans-serif" font-size="18" font-weight="700" fill="#ffffff" text-anchor="middle">${initial}</text></svg>`;
    feedComposerAvatar.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

function feedAvatarElement(username, avatarUrl, className = "feed-avatar") {
    if (avatarUrl) {
        const avatar = document.createElement("img");
        avatar.className = className;
        avatar.alt = "";
        setAvatarImage(avatar, avatarUrl);
        return avatar;
    }
    const initial = document.createElement("span");
    initial.className = `${className} feed-avatar-initial`;
    initial.textContent = (username || "?").charAt(0).toUpperCase();
    return initial;
}

async function feedImageObjectUrl(post) {
    if (feedImageUrls.has(post.id)) return feedImageUrls.get(post.id);
    const response = await fetch(`${API_URL}/feed/${encodeURIComponent(post.id)}/image`, {
        headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!response.ok) throw new Error("Không thể tải ảnh bài đăng.");
    const url = URL.createObjectURL(await response.blob());
    feedImageUrls.set(post.id, url);
    return url;
}

function updateFeedCounts(entry) {
    const { post } = entry;
    const total = post.reaction_count ?? post.like_count ?? 0;
    if (entry.likeCountEl) {
        entry.likeCountEl.textContent = total > 0
            ? `${reactionTopEmojis(post) || "❤️"} ${total}`
            : "";
        entry.likeCountEl.title = "Xem ai đã thả cảm xúc";
    }
    if (entry.commentCountEl) {
        entry.commentCountEl.textContent = post.comment_count > 0 ? `${post.comment_count} bình luận` : "";
    }
    entry.countsRow?.classList.toggle(
        "hidden",
        !(total > 0 || post.comment_count > 0),
    );
    if (entry.likeButton) {
        const mine = post.my_reaction ? REACTION_BY_TYPE[post.my_reaction] : null;
        entry.likeButton.classList.toggle("liked", Boolean(mine));
        entry.likeButton.setAttribute("aria-pressed", mine ? "true" : "false");
        entry.likeButton.style.color = mine ? mine.color : "";
        const icon = entry.likeButton.querySelector(".feed-reaction-icon");
        const label = entry.likeButton.querySelector(".feed-reaction-label");
        if (icon) icon.textContent = mine ? mine.emoji : "🤍";
        if (label) label.textContent = mine ? mine.label : "Thích";
    }
    if (entry.reactionPicker) {
        entry.reactionPicker.querySelectorAll(".feed-reaction-option").forEach((option) => {
            option.classList.toggle("selected", option.dataset.reaction === post.my_reaction);
        });
    }
}

function renderFeedPost(post, { prepend = false, container = feedList, registry = feedEntries } = {}) {
    if (!container || registry.has(post.id)) return registry.get(post.id) || null;
    const card = document.createElement("article");
    card.className = "feed-post";
    card.dataset.feedPostId = post.id;

    const header = document.createElement("header");
    header.className = "feed-post-header";
    const identity = document.createElement("div");
    identity.className = "feed-post-identity";
    const name = document.createElement("strong");
    name.textContent = post.display_name || post.username;
    name.setAttribute("data-no-i18n", "");
    const time = document.createElement("small");
    time.textContent = storyTimeAgo(post.created_at);
    identity.append(name, time);
    const headerAvatar = feedAvatarElement(post.username, post.avatar_url);
    headerAvatar.classList.add("profile-clickable");
    headerAvatar.title = "Xem trang cá nhân";
    headerAvatar.addEventListener("click", () => openProfilePage(post.username));
    name.classList.add("profile-clickable");
    name.title = "Xem trang cá nhân";
    name.addEventListener("click", () => openProfilePage(post.username));
    header.append(headerAvatar, identity);

    const entry = {
        post,
        card,
        commentsLoaded: false,
        commentsCursor: null,
        commentsLoading: false,
    };

    if (post.is_mine) {
        const menuWrap = document.createElement("div");
        menuWrap.className = "feed-post-menu-wrap";
        const menuButton = document.createElement("button");
        menuButton.type = "button";
        menuButton.className = "feed-post-menu-btn";
        menuButton.textContent = "⋯";
        menuButton.title = "Tùy chọn bài đăng";
        menuButton.setAttribute("aria-label", "Tùy chọn bài đăng");
        const menu = document.createElement("div");
        menu.className = "feed-post-menu hidden";
        const deleteButton = document.createElement("button");
        deleteButton.type = "button";
        deleteButton.className = "feed-post-delete-btn";
        deleteButton.textContent = "Xóa bài";
        deleteButton.addEventListener("click", () => deleteFeedPost(entry));
        menu.append(deleteButton);
        menuButton.addEventListener("click", (event) => {
            event.stopPropagation();
            document.querySelectorAll(".feed-post-menu").forEach((item) => {
                if (item !== menu) item.classList.add("hidden");
            });
            menu.classList.toggle("hidden");
        });
        menuWrap.append(menuButton, menu);
        header.append(menuWrap);
    }
    card.append(header);

    if (post.caption) {
        const caption = document.createElement("p");
        caption.className = "feed-post-caption";
        caption.textContent = post.caption;
        caption.setAttribute("data-no-i18n", "");
        card.append(caption);
    }

    if (post.has_video) {
        card.append(createFeedVideoElement(post));
    }

    if (post.has_image) {
        const imageButton = document.createElement("button");
        imageButton.type = "button";
        imageButton.className = "feed-post-image-btn";
        imageButton.setAttribute("aria-label", "Phóng to ảnh bài đăng");
        const image = document.createElement("img");
        image.className = "feed-post-image";
        image.alt = "Ảnh bài đăng";
        image.loading = "lazy";
        imageButton.append(image);
        imageButton.addEventListener("click", async () => {
            try {
                openFeedLightbox(await feedImageObjectUrl(post));
            } catch (error) {
                showToast(error.message || "Không thể tải ảnh bài đăng.", "error");
            }
        });
        card.append(imageButton);
        feedImageObjectUrl(post)
            .then((url) => { image.src = url; })
            .catch((error) => console.error("Không thể tải ảnh bài đăng:", error));
    }

    const countsRow = document.createElement("div");
    countsRow.className = "feed-post-counts";
    const likeCountEl = document.createElement("button");
    likeCountEl.type = "button";
    likeCountEl.className = "feed-like-count";
    likeCountEl.addEventListener("click", () => openReactionDetail(entry));
    const commentCountEl = document.createElement("button");
    commentCountEl.type = "button";
    commentCountEl.className = "feed-comment-count";
    commentCountEl.addEventListener("click", () => toggleFeedComments(entry, true));
    countsRow.append(likeCountEl, commentCountEl);
    card.append(countsRow);

    const actions = document.createElement("div");
    actions.className = "feed-post-actions";
    const likeWrap = document.createElement("div");
    likeWrap.className = "feed-like-wrap";
    const likeButton = document.createElement("button");
    likeButton.type = "button";
    likeButton.className = "feed-action-btn feed-like-btn";
    likeButton.innerHTML = '<span class="feed-reaction-icon" aria-hidden="true">🤍</span><span class="feed-reaction-label">Thích</span>';
    likeButton.title = "Bấm để thả ❤️, giữ hoặc rê chuột để chọn cảm xúc";
    const reactionPicker = document.createElement("div");
    reactionPicker.className = "feed-reaction-picker";
    reactionPicker.setAttribute("role", "group");
    reactionPicker.setAttribute("aria-label", "Chọn biểu tượng cảm xúc");
    for (const reaction of REACTIONS) {
        const option = document.createElement("button");
        option.type = "button";
        option.className = "feed-reaction-option";
        option.dataset.reaction = reaction.type;
        option.innerHTML = `<span aria-hidden="true">${reaction.emoji}</span><small>${reaction.label}</small>`;
        option.title = reaction.label;
        option.setAttribute("aria-label", reaction.label);
        option.addEventListener("click", (event) => {
            event.stopPropagation();
            likeWrap.classList.remove("picker-open");
            document.activeElement?.blur?.();
            setFeedReaction(entry, reaction.type);
        });
        reactionPicker.append(option);
    }
    likeWrap.append(reactionPicker, likeButton);
    // Bấm nhanh = ❤️ (hoặc bỏ cảm xúc hiện tại); hover/nhấn giữ mở thanh biểu tượng.
    let pressTimer = null;
    let longPressed = false;
    likeButton.addEventListener("pointerdown", () => {
        longPressed = false;
        pressTimer = setTimeout(() => {
            longPressed = true;
            likeWrap.classList.add("picker-open");
        }, 450);
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((name) =>
        likeButton.addEventListener(name, () => clearTimeout(pressTimer)));
    likeButton.addEventListener("click", () => {
        if (longPressed) { longPressed = false; return; }
        setFeedReaction(entry, entry.post.my_reaction || "love");
    });
    entry.reactionPicker = reactionPicker;
    const commentButton = document.createElement("button");
    commentButton.type = "button";
    commentButton.className = "feed-action-btn feed-comment-btn";
    commentButton.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H6l-3 2v-6.5A7.5 7.5 0 1 1 20 11.5Z"/></svg><span>Bình luận</span>';
    commentButton.addEventListener("click", () => toggleFeedComments(entry));
    actions.append(likeWrap, commentButton);
    card.append(actions);

    // Bình luận inline: danh sách + ô nhập, chỉ tải khi mở lần đầu.
    const commentsSection = document.createElement("section");
    commentsSection.className = "feed-comments hidden";
    commentsSection.setAttribute("aria-label", "Bình luận");
    const commentList = document.createElement("div");
    commentList.className = "feed-comment-list";
    const loadMoreCommentsButton = document.createElement("button");
    loadMoreCommentsButton.type = "button";
    loadMoreCommentsButton.className = "feed-load-more-comments hidden";
    loadMoreCommentsButton.textContent = "Xem thêm bình luận";
    loadMoreCommentsButton.addEventListener("click", () => loadFeedComments(entry));
    const commentForm = document.createElement("form");
    commentForm.className = "feed-comment-form";
    const commentInput = document.createElement("input");
    commentInput.type = "text";
    commentInput.maxLength = 500;
    commentInput.placeholder = "Viết bình luận...";
    commentInput.setAttribute("aria-label", "Viết bình luận");
    const commentSubmit = document.createElement("button");
    commentSubmit.type = "submit";
    commentSubmit.className = "feed-comment-submit";
    commentSubmit.textContent = "Gửi";
    commentForm.append(
        feedAvatarElement(currentUsername, myAvatarUrl, "feed-avatar feed-avatar-small"),
        commentInput,
        commentSubmit,
    );
    commentForm.addEventListener("submit", (event) => {
        event.preventDefault();
        submitFeedComment(entry);
    });
    commentsSection.append(commentList, loadMoreCommentsButton, commentForm);
    card.append(commentsSection);

    Object.assign(entry, {
        countsRow,
        likeCountEl,
        commentCountEl,
        likeButton,
        commentsSection,
        commentList,
        loadMoreCommentsButton,
        commentInput,
        commentSubmit,
    });
    registry.set(post.id, entry);
    entry.registry = registry;
    updateFeedCounts(entry);
    if (prepend) container.prepend(card);
    else container.append(card);
    if (container === feedList) feedEmpty?.classList.add("hidden");
    return entry;
}

function removeFeedPost(postId) {
    const entry = feedEntries.get(postId);
    if (!entry) return;
    entry.card.remove();
    feedEntries.delete(postId);
    const cachedUrl = feedImageUrls.get(postId);
    if (cachedUrl) {
        URL.revokeObjectURL(cachedUrl);
        feedImageUrls.delete(postId);
    }
    if (!feedEntries.size && feedLoadedOnce) feedEmpty?.classList.remove("hidden");
}

async function loadFeed(reset = false) {
    if (!feedList || feedLoadingPage || !currentUsername) return;
    if (!reset && feedLoadedOnce && !feedNextCursor) return;
    feedLoadingPage = true;
    feedLoading?.classList.remove("hidden");
    try {
        const cursor = reset ? "" : (feedNextCursor || "");
        const params = new URLSearchParams({ limit: String(FEED_PAGE_SIZE) });
        if (cursor) params.set("cursor", cursor);
        const data = await apiFetch(`/feed?${params.toString()}`);
        if (reset) {
            feedEntries.forEach((entry) => entry.card.remove());
            feedEntries.clear();
            feedPendingNewPosts = 0;
            updateFeedNewPostsButton();
        }
        (Array.isArray(data.posts) ? data.posts : []).forEach((post) => renderFeedPost(post));
        feedNextCursor = data.next_cursor || null;
        feedLoadedOnce = true;
        feedEmpty?.classList.toggle("hidden", feedEntries.size > 0);
    } catch (error) {
        console.error("Không thể tải bảng tin:", error);
        if (isFeedOpen()) showToast(error.message || "Không thể tải bảng tin.", "error");
    } finally {
        feedLoadingPage = false;
        feedLoading?.classList.add("hidden");
    }
}

async function setFeedReaction(entry, reactionType) {
    if (entry.likeButton.disabled) return;
    entry.likeButton.disabled = true;
    try {
        const data = await apiFetch(`/feed/${encodeURIComponent(entry.post.id)}/reaction`, {
            method: "POST",
            body: JSON.stringify({ reaction: reactionType }),
        });
        Object.assign(entry.post, {
            my_reaction: data.my_reaction || null,
            reaction_count: data.reaction_count,
            reaction_counts: data.reaction_counts,
            reactions_top: data.reactions_top,
            like_count: data.like_count,
            liked_by_me: Boolean(data.liked),
        });
        updateFeedCounts(entry);
        syncProfilePostReaction(entry.post);
    } catch (error) {
        showToast(error.message || "Không thể thả cảm xúc.", "error");
    } finally {
        entry.likeButton.disabled = false;
    }
}

async function openReactionDetail(entry) {
    try {
        const data = await apiFetch(`/feed/${encodeURIComponent(entry.post.id)}/reactions`);
        document.getElementById("reaction-detail-modal")?.remove();
        const modal = document.createElement("div");
        modal.id = "reaction-detail-modal";
        modal.className = "modal-overlay";
        const card = document.createElement("section");
        card.className = "reaction-detail-card";
        card.setAttribute("role", "dialog");
        card.setAttribute("aria-label", "Cảm xúc về bài đăng");
        const title = document.createElement("h3");
        title.textContent = "Cảm xúc về bài đăng";
        const close = document.createElement("button");
        close.type = "button";
        close.className = "world-close-btn";
        close.textContent = "×";
        close.setAttribute("aria-label", "Đóng");
        close.addEventListener("click", () => modal.remove());
        const list = document.createElement("div");
        list.className = "reaction-detail-list";
        for (const item of data.reactions || []) {
            const row = document.createElement("button");
            row.type = "button";
            row.className = "reaction-detail-row";
            const reaction = REACTION_BY_TYPE[item.reaction];
            row.append(
                feedAvatarElement(item.username, item.avatar_url, "feed-avatar feed-avatar-small"),
            );
            const name = document.createElement("span");
            name.textContent = item.display_name || item.username;
            name.setAttribute("data-no-i18n", "");
            const emoji = document.createElement("span");
            emoji.className = "reaction-detail-emoji";
            emoji.textContent = reaction ? reaction.emoji : "";
            emoji.title = reaction ? reaction.label : "";
            row.append(name, emoji);
            row.addEventListener("click", () => {
                modal.remove();
                openProfilePage(item.username);
            });
            list.append(row);
        }
        if (!(data.reactions || []).length) {
            const empty = document.createElement("p");
            empty.className = "feed-empty";
            empty.textContent = "Chưa có cảm xúc nào.";
            list.append(empty);
        }
        card.append(close, title, list);
        modal.append(card);
        modal.addEventListener("click", (event) => {
            if (event.target === modal) modal.remove();
        });
        document.body.append(modal);
    } catch (error) {
        showToast(error.message || "Không thể tải cảm xúc.", "error");
    }
}

function renderFeedComment(entry, comment) {
    if (entry.commentList.querySelector(`[data-feed-comment-id="${comment.id}"]`)) return;
    const item = document.createElement("div");
    item.className = "feed-comment";
    item.dataset.feedCommentId = comment.id;
    const bubble = document.createElement("div");
    bubble.className = "feed-comment-bubble";
    const name = document.createElement("strong");
    name.textContent = comment.display_name || comment.username;
    name.setAttribute("data-no-i18n", "");
    const text = document.createElement("p");
    text.textContent = comment.text;
    text.setAttribute("data-no-i18n", "");
    const time = document.createElement("small");
    time.textContent = storyTimeAgo(comment.created_at);
    bubble.append(name, text, time);
    const commentAvatar = feedAvatarElement(comment.username, comment.avatar_url, "feed-avatar feed-avatar-small");
    commentAvatar.classList.add("profile-clickable");
    commentAvatar.title = "Xem trang cá nhân";
    commentAvatar.addEventListener("click", () => openProfilePage(comment.username));
    name.classList.add("profile-clickable");
    name.addEventListener("click", () => openProfilePage(comment.username));
    item.append(commentAvatar, bubble);
    if (comment.is_mine || entry.post.is_mine) {
        const deleteButton = document.createElement("button");
        deleteButton.type = "button";
        deleteButton.className = "feed-comment-delete-btn";
        deleteButton.textContent = "×";
        deleteButton.title = "Xóa bình luận";
        deleteButton.setAttribute("aria-label", "Xóa bình luận");
        deleteButton.addEventListener("click", () => deleteFeedComment(entry, comment.id));
        item.append(deleteButton);
    }
    entry.commentList.append(item);
}

async function loadFeedComments(entry) {
    if (entry.commentsLoading) return;
    entry.commentsLoading = true;
    try {
        const params = new URLSearchParams({ limit: "50" });
        if (entry.commentsCursor) params.set("cursor", entry.commentsCursor);
        const data = await apiFetch(
            `/feed/${encodeURIComponent(entry.post.id)}/comments?${params.toString()}`,
        );
        (Array.isArray(data.comments) ? data.comments : []).forEach((comment) =>
            renderFeedComment(entry, comment));
        entry.commentsCursor = data.next_cursor || null;
        entry.commentsLoaded = true;
        entry.loadMoreCommentsButton?.classList.toggle("hidden", !entry.commentsCursor);
        if (typeof data.comment_count === "number") {
            entry.post.comment_count = data.comment_count;
            updateFeedCounts(entry);
        }
    } catch (error) {
        showToast(error.message || "Không thể tải bình luận.", "error");
    } finally {
        entry.commentsLoading = false;
    }
}

function toggleFeedComments(entry, forceOpen = false) {
    const willOpen = forceOpen || entry.commentsSection.classList.contains("hidden");
    entry.commentsSection.classList.toggle("hidden", !willOpen);
    if (willOpen) {
        if (!entry.commentsLoaded) loadFeedComments(entry);
        entry.commentInput?.focus();
    }
}

async function submitFeedComment(entry) {
    const text = (entry.commentInput?.value || "").trim();
    if (!text || entry.commentSubmit.disabled) return;
    entry.commentSubmit.disabled = true;
    try {
        const data = await apiFetch(`/feed/${encodeURIComponent(entry.post.id)}/comments`, {
            method: "POST",
            body: JSON.stringify({ text }),
        });
        entry.commentInput.value = "";
        renderFeedComment(entry, data.comment);
        entry.commentsLoaded = true;
        if (typeof data.comment_count === "number") {
            entry.post.comment_count = data.comment_count;
            updateFeedCounts(entry);
        }
    } catch (error) {
        showToast(error.message || "Không thể gửi bình luận.", "error");
    } finally {
        entry.commentSubmit.disabled = false;
        entry.commentInput?.focus();
    }
}

async function deleteFeedComment(entry, commentId) {
    if (!window.confirm("Xóa bình luận này?")) return;
    try {
        const data = await apiFetch(
            `/feed/${encodeURIComponent(entry.post.id)}/comments/${encodeURIComponent(commentId)}`,
            { method: "DELETE" },
        );
        entry.commentList
            .querySelector(`[data-feed-comment-id="${commentId}"]`)
            ?.remove();
        if (typeof data.comment_count === "number") {
            entry.post.comment_count = data.comment_count;
            updateFeedCounts(entry);
        }
        showToast("Đã xóa bình luận.");
    } catch (error) {
        showToast(error.message || "Không thể xóa bình luận.", "error");
    }
}

async function deleteFeedPost(entry) {
    if (!window.confirm("Xóa bài đăng này? Mọi người sẽ không xem được nữa.")) return;
    try {
        await apiFetch(`/feed/${encodeURIComponent(entry.post.id)}`, { method: "DELETE" });
        removeFeedPost(entry.post.id);
        removeProfilePost(entry.post.id);
        showToast("Đã xóa bài đăng.");
    } catch (error) {
        showToast(error.message || "Không thể xóa bài đăng.", "error");
    }
}

// ---------- Soạn bài ----------
function setFeedComposerStatus(message) {
    if (feedComposerStatus) feedComposerStatus.textContent = message || "";
}

function updateFeedPostButtonState() {
    if (!feedPostButton) return;
    const hasText = Boolean((feedComposerText?.value || "").trim());
    feedPostButton.disabled = feedPosting
        || !(hasText || feedComposerBlob || feedComposerVideoBlob);
}

function stopFeedCamera() {
    feedComposerStream?.getTracks().forEach((track) => track.stop());
    feedComposerStream = null;
    if (feedCameraPreview) {
        feedCameraPreview.srcObject = null;
        feedCameraPreview.classList.add("hidden");
    }
    feedCaptureButton?.classList.add("hidden");
    feedCameraCancelButton?.classList.add("hidden");
    feedTakePhotoButton?.classList.remove("hidden");
}

function showFeedPhotoPreview(blob) {
    feedComposerBlob = blob;
    feedComposerVideoBlob = null;
    feedComposerPosterBlob = null;
    feedComposerVideoDuration = 0;
    const videoPreview = document.getElementById("feed-composer-video-preview");
    if (videoPreview) {
        videoPreview.pause();
        videoPreview.removeAttribute("src");
        videoPreview.classList.add("hidden");
    }
    feedComposerPreview?.classList.remove("hidden");
    if (feedComposerPreviewUrl) URL.revokeObjectURL(feedComposerPreviewUrl);
    feedComposerPreviewUrl = URL.createObjectURL(blob);
    stopFeedCamera();
    if (feedComposerPreview) feedComposerPreview.src = feedComposerPreviewUrl;
    feedComposerPreviewWrap?.classList.remove("hidden");
    setFeedComposerStatus("");
    updateFeedPostButtonState();
}

function clearFeedPhoto() {
    feedComposerBlob = null;
    feedComposerVideoBlob = null;
    feedComposerPosterBlob = null;
    feedComposerVideoDuration = 0;
    const videoPreview = document.getElementById("feed-composer-video-preview");
    if (videoPreview) {
        videoPreview.pause();
        videoPreview.removeAttribute("src");
        videoPreview.classList.add("hidden");
    }
    feedComposerPreview?.classList.remove("hidden");
    if (feedComposerPreviewUrl) URL.revokeObjectURL(feedComposerPreviewUrl);
    feedComposerPreviewUrl = "";
    if (feedComposerPreview) feedComposerPreview.removeAttribute("src");
    feedComposerPreviewWrap?.classList.add("hidden");
    if (feedFileInput) feedFileInput.value = "";
    updateFeedPostButtonState();
}

async function startFeedCamera() {
    if (!navigator.mediaDevices?.getUserMedia) {
        showToast("Trình duyệt không hỗ trợ camera hoặc trang chưa được mở qua HTTPS.", "error");
        return;
    }
    try {
        feedComposerStream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "environment" },
            audio: false,
        });
        feedCameraPreview.srcObject = feedComposerStream;
        await feedCameraPreview.play();
        feedCameraPreview.classList.remove("hidden");
        feedCaptureButton?.classList.remove("hidden");
        feedCameraCancelButton?.classList.remove("hidden");
        feedTakePhotoButton?.classList.add("hidden");
        setFeedComposerStatus("");
    } catch (error) {
        stopFeedCamera();
        showToast("Không thể mở camera. Hãy kiểm tra quyền truy cập camera và thử lại.", "error");
    }
}

feedComposerText?.addEventListener("input", updateFeedPostButtonState);
feedAddPhotoButton?.addEventListener("click", () => feedFileInput?.click());
feedFileInput?.addEventListener("change", async () => {
    const file = feedFileInput.files?.[0];
    if (!file) return;
    setFeedComposerStatus("Đang xử lý ảnh...");
    try {
        const bitmap = await createImageBitmap(file);
        // Dùng chung bộ nén ảnh của story: cạnh dài ~1280, JPEG < 1,5 MB.
        const blob = await compressStoryImage(bitmap, bitmap.width, bitmap.height);
        bitmap.close?.();
        showFeedPhotoPreview(blob);
    } catch (error) {
        setFeedComposerStatus("");
        showToast(error.message || "Không thể đọc ảnh đã chọn.", "error");
    }
});
feedTakePhotoButton?.addEventListener("click", startFeedCamera);
feedCameraCancelButton?.addEventListener("click", stopFeedCamera);
feedCaptureButton?.addEventListener("click", async () => {
    if (!feedCameraPreview?.videoWidth) {
        showToast("Camera chưa sẵn sàng. Vui lòng thử lại.", "error");
        return;
    }
    try {
        const blob = await compressStoryImage(
            feedCameraPreview,
            feedCameraPreview.videoWidth,
            feedCameraPreview.videoHeight,
        );
        showFeedPhotoPreview(blob);
    } catch (error) {
        showToast(error.message || "Không thể chụp ảnh. Vui lòng thử lại.", "error");
    }
});
feedComposerRemovePhotoButton?.addEventListener("click", clearFeedPhoto);
feedPostButton?.addEventListener("click", async () => {
    const caption = (feedComposerText?.value || "").trim();
    if (feedPosting || (!caption && !feedComposerBlob && !feedComposerVideoBlob)) return;
    feedPosting = true;
    updateFeedPostButtonState();
    setFeedComposerStatus("Đang đăng bài...");
    try {
        const formData = new FormData();
        formData.append("caption", caption);
        if (feedComposerVideoBlob) {
            const extension = feedComposerVideoBlob.type.includes("webm") ? "webm"
                : feedComposerVideoBlob.type.includes("quicktime") ? "mov" : "mp4";
            formData.append(
                "file",
                new File([feedComposerVideoBlob], `feed-${Date.now()}.${extension}`,
                    { type: feedComposerVideoBlob.type || "video/mp4" }),
            );
            if (feedComposerPosterBlob) {
                formData.append(
                    "poster",
                    new File([feedComposerPosterBlob], "poster.jpg", { type: "image/jpeg" }),
                );
            }
            formData.append("duration", String(feedComposerVideoDuration || 0));
        } else if (feedComposerBlob) {
            formData.append(
                "file",
                new File([feedComposerBlob], `feed-${Date.now()}.jpg`, { type: "image/jpeg" }),
            );
        }
        const data = await apiFetch("/feed", { method: "POST", body: formData });
        if (feedComposerText) feedComposerText.value = "";
        clearFeedPhoto();
        setFeedComposerStatus("");
        feedLoadedOnce = true;
        renderFeedPost(data.post, { prepend: true });
        feedScroll?.scrollTo({ top: 0, behavior: "smooth" });
        showToast("Đã đăng bài lên bảng tin.");
    } catch (error) {
        setFeedComposerStatus("");
        showToast(error.message || "Không thể đăng bài.", "error");
    } finally {
        feedPosting = false;
        updateFeedPostButtonState();
    }
});

// ---------- Điều hướng + phân trang + phóng to ảnh ----------
railFeedButton?.addEventListener("click", openFeed);
feedBackButton?.addEventListener("click", () => {
    closeFeed();
    closeGoldDashboard();
});
feedRefreshButton?.addEventListener("click", () => loadFeed(true));
feedNewPostsButton?.addEventListener("click", async () => {
    await loadFeed(true);
    feedScroll?.scrollTo({ top: 0, behavior: "smooth" });
});
if (feedSentinel && feedScroll && "IntersectionObserver" in window) {
    new IntersectionObserver(
        (entries) => {
            if (entries.some((item) => item.isIntersecting) && isFeedOpen()) loadFeed(false);
        },
        { root: feedScroll, rootMargin: "600px 0px" },
    ).observe(feedSentinel);
}
document.addEventListener("click", (event) => {
    if (!event.target.closest?.(".feed-like-wrap")) {
        document.querySelectorAll(".feed-like-wrap.picker-open").forEach((wrap) =>
            wrap.classList.remove("picker-open"));
    }
    if (!event.target.closest?.(".feed-post-menu-wrap")) {
        document.querySelectorAll(".feed-post-menu").forEach((menu) =>
            menu.classList.add("hidden"));
    }
});

function openFeedLightbox(url) {
    if (!feedLightbox || !feedLightboxImage) return;
    feedLightboxImage.src = url;
    feedLightbox.classList.remove("hidden");
}

function closeFeedLightbox() {
    feedLightbox?.classList.add("hidden");
    feedLightboxImage?.removeAttribute("src");
}

feedLightboxCloseButton?.addEventListener("click", closeFeedLightbox);
feedLightbox?.addEventListener("click", (event) => {
    if (event.target === feedLightbox) closeFeedLightbox();
});
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && feedLightbox && !feedLightbox.classList.contains("hidden")) {
        closeFeedLightbox();
    }
});

// ---------- Realtime qua inbox ----------
function handleFeedRealtime(data) {
    if (data.type === "feed_post_new") {
        if (feedEntries.has(data.post_id)) return;
        feedPendingNewPosts += 1;
        if (isFeedOpen()) updateFeedNewPostsButton();
        else railFeedBadge?.classList.remove("hidden");
        return;
    }
    const entry = feedEntries.get(data.post_id);
    if (data.type === "feed_post_deleted") {
        removeFeedPost(data.post_id);
        return;
    }
    if (!entry) return; // Bài chưa tải trong bảng tin: không cần làm gì.
    if ((data.type === "feed_post_reaction" || data.type === "feed_post_liked")
        && typeof data.reaction_count === "number") {
        entry.post.reaction_count = data.reaction_count;
        entry.post.reaction_counts = data.reaction_counts;
        entry.post.reactions_top = data.reactions_top;
        entry.post.like_count = data.like_count ?? data.reaction_count;
        updateFeedCounts(entry);
        syncProfilePostReaction(entry.post);
    } else if (data.type === "feed_comment_new") {
        if (typeof data.comment_count === "number") {
            entry.post.comment_count = data.comment_count;
            updateFeedCounts(entry);
        }
        // Chỉ chèn khi phần bình luận đã tải; chưa tải thì số đếm là đủ.
        if (entry.commentsLoaded && data.comment) renderFeedComment(entry, data.comment);
    } else if (data.type === "feed_comment_deleted") {
        entry.commentList
            .querySelector(`[data-feed-comment-id="${data.comment_id}"]`)
            ?.remove();
        if (typeof data.comment_count === "number") {
            entry.post.comment_count = data.comment_count;
            updateFeedCounts(entry);
        }
    }
}

function resetFeedState() {
    closeFeed();
    closeFeedLightbox();
    if (typeof stopFeedVideoRecording === "function") stopFeedVideoRecording(true);
    if (typeof closeReels === "function") closeReels();
    clearFeedPhoto();
    if (feedComposerText) feedComposerText.value = "";
    setFeedComposerStatus("");
    feedEntries.forEach((entry) => entry.card.remove());
    feedEntries.clear();
    feedImageUrls.forEach((url) => URL.revokeObjectURL(url));
    feedImageUrls.clear();
    feedLoadedOnce = false;
    feedNextCursor = null;
    feedPendingNewPosts = 0;
    feedPosting = false;
    railFeedBadge?.classList.add("hidden");
    updateFeedNewPostsButton();
    updateFeedPostButtonState();
    myAvatarUrl = "";
}

// ============================================================
// TRANG CÁ NHÂN kiểu Facebook — ảnh bìa, avatar, thống kê,
// lưới bài đăng + dòng thời gian, story của chủ trang.
// ============================================================
const profilePanel = document.getElementById("profile-panel");
const profileScroll = document.getElementById("profile-scroll");
const profileCoverImg = document.getElementById("profile-cover-img");
const profileCoverPlaceholder = document.getElementById("profile-cover-placeholder");
const profileCoverButton = document.getElementById("profile-cover-btn");
const profileCoverInput = document.getElementById("profile-cover-input");
const profilePageAvatar = document.getElementById("profile-page-avatar");
const profileAvatarButton = document.getElementById("profile-avatar-btn");
const profileAvatarPageInput = document.getElementById("profile-avatar-page-input");
const profileDisplayName = document.getElementById("profile-display-name");
const profileUsernameLine = document.getElementById("profile-username-line");
const profileBioLine = document.getElementById("profile-bio-line");
const profileEditButton = document.getElementById("profile-edit-btn");
const profileMessageButton = document.getElementById("profile-message-btn");
const profileEditForm = document.getElementById("profile-edit-form");
const profileEditName = document.getElementById("profile-edit-name");
const profileEditBio = document.getElementById("profile-edit-bio");
const profileEditStatus = document.getElementById("profile-edit-status");
const profileGrid = document.getElementById("profile-grid");
const profilePostsList = document.getElementById("profile-posts");
const profilePostsEmpty = document.getElementById("profile-posts-empty");
const profileLoadMoreButton = document.getElementById("profile-load-more");
const profileStoriesSection = document.getElementById("profile-stories-section");
const profileStoriesEl = document.getElementById("profile-stories");

let profilePageUsername = "";
let profilePageData = null;
let profileNextCursor = null;
let profileLoadingPosts = false;
const profileEntries = new Map();

function isProfileOpen() {
    return Boolean(profilePanel && !profilePanel.classList.contains("hidden"));
}

function closeProfilePage() {
    profilePanel?.classList.add("hidden");
}

function resetProfileState() {
    closeProfilePage();
    profilePageUsername = "";
    profilePageData = null;
    profileNextCursor = null;
    profileEntries.forEach((entry) => entry.card.remove());
    profileEntries.clear();
    profileGrid?.replaceChildren();
    profileStoriesEl?.replaceChildren();
}

function removeProfilePost(postId) {
    const entry = profileEntries.get(postId);
    if (entry) {
        entry.card.remove();
        profileEntries.delete(postId);
    }
    profileGrid?.querySelector(`[data-profile-post-id="${postId}"]`)?.remove();
}

function syncProfilePostReaction(post) {
    const entry = profileEntries.get(post.id);
    if (!entry || entry.post === post) return;
    Object.assign(entry.post, {
        my_reaction: post.my_reaction,
        reaction_count: post.reaction_count,
        reaction_counts: post.reaction_counts,
        reactions_top: post.reactions_top,
        like_count: post.like_count,
        liked_by_me: post.liked_by_me,
    });
    updateFeedCounts(entry);
}

async function openProfilePage(username) {
    if (!username || !currentUsername || !profilePanel) return;
    hideFeedPanel();
    document.getElementById("gold-dashboard")?.classList.add("hidden");
    document.getElementById("rail-gold-dashboard-btn")?.classList.remove("active");
    document.getElementById("rail-feed-btn")?.classList.remove("active");
    profilePanel.classList.remove("hidden");
    profileScroll?.scrollTo({ top: 0 });
    if (profilePageUsername !== username) {
        profilePageUsername = username;
        profileNextCursor = null;
        profileEntries.forEach((entry) => entry.card.remove());
        profileEntries.clear();
        profileGrid?.replaceChildren();
        profileStoriesEl?.replaceChildren();
        profileEditForm?.classList.add("hidden");
    }
    try {
        const data = await apiFetch(`/profile/${encodeURIComponent(username)}/page`);
        if (profilePageUsername !== username) return;
        profilePageData = data;
        renderProfilePage(data);
        await loadProfilePosts(true);
    } catch (error) {
        showToast(error.message || "Không thể tải trang cá nhân.", "error");
    }
}

function renderProfilePage(data) {
    const profile = data.profile || {};
    const isMe = Boolean(profile.is_me);
    if (profileDisplayName) profileDisplayName.textContent = profile.display_name || profile.username || "";
    if (profileUsernameLine) profileUsernameLine.textContent = `@${profile.username || ""}`;
    if (profileBioLine) {
        profileBioLine.textContent = profile.bio || "";
        profileBioLine.classList.toggle("hidden", !profile.bio);
    }
    if (profilePageAvatar) {
        if (profile.avatar_url) {
            setAvatarImage(profilePageAvatar, profile.avatar_url);
        } else {
            const initial = (profile.display_name || profile.username || "?").charAt(0).toUpperCase();
            const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 160"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#38bdf8"/><stop offset="1" stop-color="#0284c7"/></linearGradient></defs><rect width="160" height="160" fill="url(#g)"/><text x="80" y="104" font-family="Arial, sans-serif" font-size="72" font-weight="700" fill="#ffffff" text-anchor="middle">${initial}</text></svg>`;
            profilePageAvatar.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
        }
    }
    const hasCover = Boolean(profile.cover_url);
    profileCoverImg?.classList.toggle("hidden", !hasCover);
    profileCoverPlaceholder?.classList.toggle("hidden", hasCover);
    if (hasCover && profileCoverImg) loadProtectedMedia(profileCoverImg, profile.cover_url);
    profileCoverButton?.classList.toggle("hidden", !isMe);
    profileAvatarButton?.classList.toggle("hidden", !isMe);
    profileEditButton?.classList.toggle("hidden", !isMe);
    profileMessageButton?.classList.toggle("hidden", isMe);
    const stats = data.stats || {};
    const setStat = (id, value) => {
        const el = document.getElementById(id);
        if (el) el.textContent = String(value ?? 0);
    };
    setStat("profile-stat-posts", stats.post_count);
    setStat("profile-stat-stories", stats.story_count);
    setStat("profile-stat-friends", stats.friend_count);
    setStat("profile-stat-followers", stats.follower_count);
    setStat("profile-stat-following", stats.following_count);
    if (typeof renderProfileRelationship === "function") {
        renderProfileRelationship(data.relationship || {}, isMe, profile.username);
    }
    // Story đang hiển thị của chủ trang: bấm mở trình xem story.
    const stories = Array.isArray(data.stories) ? data.stories : [];
    profileStoriesSection?.classList.toggle("hidden", !stories.length);
    profileStoriesEl?.replaceChildren();
    stories.forEach((story) => {
        const tile = document.createElement("button");
        tile.type = "button";
        tile.className = "profile-story-tile";
        tile.title = "Xem story";
        tile.setAttribute("aria-label", "Xem story");
        const img = document.createElement("img");
        img.alt = "Ảnh story";
        tile.append(img);
        storyImageObjectUrl(story).then((url) => { img.src = url; }).catch(() => {});
        tile.addEventListener("click", async () => {
            await loadStories();
            openStoryViewer(profile.username);
        });
        profileStoriesEl?.append(tile);
    });
}

async function loadProfilePosts(reset = false) {
    if (!profilePageUsername || profileLoadingPosts) return;
    if (!reset && !profileNextCursor && profileEntries.size) return;
    profileLoadingPosts = true;
    try {
        const params = new URLSearchParams({ limit: "10" });
        if (!reset && profileNextCursor) params.set("cursor", profileNextCursor);
        const data = await apiFetch(
            `/profile/${encodeURIComponent(profilePageUsername)}/posts?${params.toString()}`,
        );
        if (reset) {
            profileEntries.forEach((entry) => entry.card.remove());
            profileEntries.clear();
            profileGrid?.replaceChildren();
        }
        for (const post of data.posts || []) {
            renderFeedPost(post, { container: profilePostsList, registry: profileEntries });
            renderProfileGridTile(post);
        }
        profileNextCursor = data.next_cursor || null;
        profileLoadMoreButton?.classList.toggle("hidden", !profileNextCursor);
        profilePostsEmpty?.classList.toggle("hidden", profileEntries.size > 0);
    } catch (error) {
        showToast(error.message || "Không thể tải bài đăng.", "error");
    } finally {
        profileLoadingPosts = false;
    }
}

function renderProfileGridTile(post) {
    if (!profileGrid || profileGrid.querySelector(`[data-profile-post-id="${post.id}"]`)) return;
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "profile-grid-tile";
    tile.dataset.profilePostId = post.id;
    tile.title = "Mở bài đăng";
    tile.setAttribute("aria-label", "Mở bài đăng");
    if (post.has_image) {
        const img = document.createElement("img");
        img.alt = "Ảnh bài đăng";
        img.loading = "lazy";
        tile.append(img);
        feedImageObjectUrl(post).then((url) => { img.src = url; }).catch(() => {});
    } else {
        const text = document.createElement("span");
        text.className = "profile-grid-text";
        text.textContent = post.caption || "";
        text.setAttribute("data-no-i18n", "");
        tile.append(text);
    }
    const badge = document.createElement("span");
    badge.className = "profile-grid-badge";
    const total = post.reaction_count ?? post.like_count ?? 0;
    badge.textContent = `${reactionTopEmojis(post) || "🤍"} ${total} · 💬 ${post.comment_count || 0}`;
    tile.append(badge);
    tile.addEventListener("click", () => {
        const entry = profileEntries.get(post.id);
        if (!entry) return;
        entry.card.scrollIntoView({ behavior: "smooth", block: "center" });
        entry.card.classList.add("profile-post-highlight");
        setTimeout(() => entry.card.classList.remove("profile-post-highlight"), 1600);
    });
    profileGrid.append(tile);
}

async function uploadProfileImage(kind, file) {
    if (!file) return;
    try {
        const bitmap = await createImageBitmap(file);
        const blob = await compressStoryImage(bitmap, bitmap.width, bitmap.height);
        bitmap.close?.();
        const formData = new FormData();
        formData.append("file", new File([blob], `${kind}-${Date.now()}.jpg`, { type: "image/jpeg" }));
        const data = await apiFetch(`/profile/me/${kind}`, { method: "POST", body: formData });
        if (kind === "avatar") {
            myAvatarUrl = data.avatar_url;
            setAvatarImage(appRailAvatar, data.avatar_url);
            updateFeedComposerAvatar();
            showToast("Đã đổi ảnh đại diện.");
        } else {
            showToast("Đã đổi ảnh bìa.");
        }
        await openProfilePage(currentUsername);
    } catch (error) {
        showToast(error.message || "Không thể tải ảnh lên.", "error");
    }
}

document.getElementById("profile-back-btn")?.addEventListener("click", () => {
    closeProfilePage();
    closeFeed();
    closeGoldDashboard();
});
profileCoverButton?.addEventListener("click", () => profileCoverInput?.click());
profileCoverInput?.addEventListener("change", () => {
    uploadProfileImage("cover", profileCoverInput.files?.[0]);
    profileCoverInput.value = "";
});
profileAvatarButton?.addEventListener("click", () => profileAvatarPageInput?.click());
profileAvatarPageInput?.addEventListener("change", () => {
    uploadProfileImage("avatar", profileAvatarPageInput.files?.[0]);
    profileAvatarPageInput.value = "";
});
profileMessageButton?.addEventListener("click", () => {
    const profile = profilePageData?.profile;
    if (!profile) return;
    closeProfilePage();
    switchPrivateChat(profile.username, profile.avatar_url || DEFAULT_AVATAR);
});
profileEditButton?.addEventListener("click", () => {
    const profile = profilePageData?.profile || {};
    if (profileEditName) profileEditName.value = profile.display_name || "";
    if (profileEditBio) profileEditBio.value = profile.bio || "";
    if (profileEditStatus) profileEditStatus.textContent = "";
    profileEditForm?.classList.toggle("hidden");
});
document.getElementById("profile-edit-cancel")?.addEventListener("click", () => {
    profileEditForm?.classList.add("hidden");
});
profileEditForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
        // Lấy hồ sơ hiện tại để giữ nguyên số điện thoại/avatar khi lưu.
        const current = await apiFetch(`/profile/${encodeURIComponent(currentUsername)}`);
        await apiFetch(`/profile/${encodeURIComponent(currentUsername)}`, {
            method: "PUT",
            body: JSON.stringify({
                display_name: (profileEditName?.value || "").trim(),
                bio: (profileEditBio?.value || "").trim(),
                avatar_url: current.avatar_url || "",
                phone: current.phone || "",
            }),
        });
        profileEditForm.classList.add("hidden");
        showToast("Đã lưu hồ sơ.");
        await openProfilePage(currentUsername);
    } catch (error) {
        if (profileEditStatus) profileEditStatus.textContent = error.message || "Không thể lưu hồ sơ.";
    }
});
profileLoadMoreButton?.addEventListener("click", () => loadProfilePosts(false));

// ============================================================
// THÔNG BÁO ĐẨY (Web Push) — bật/tắt, đăng ký thiết bị,
// mở đúng cuộc trò chuyện/bảng tin khi bấm thông báo.
// ============================================================
const railNotifyButton = document.getElementById("rail-notify-btn");
const railNotifyDot = document.getElementById("rail-notify-dot");
const pushToggleButton = document.getElementById("push-toggle-btn");
const pushStatusText = document.getElementById("push-status-text");
const pushIosHint = document.getElementById("push-ios-hint");
let pushRegistration = null;
let pushEnabled = false;
let pushBusy = false;

function pushSupported() {
    return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

function isIosDevice() {
    return /iphone|ipad|ipod/i.test(navigator.userAgent)
        || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

function isStandaloneApp() {
    return window.matchMedia("(display-mode: standalone)").matches
        || window.navigator.standalone === true;
}

function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = window.atob(base64);
    const output = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) output[i] = raw.charCodeAt(i);
    return output;
}

function renderPushState(message = "") {
    const supported = pushSupported();
    if (railNotifyDot) railNotifyDot.classList.toggle("hidden", !pushEnabled);
    if (railNotifyButton) {
        railNotifyButton.classList.toggle("active", pushEnabled);
        railNotifyButton.title = pushEnabled ? "Thông báo đẩy: đang bật" : "Thông báo đẩy: tắt";
        railNotifyButton.setAttribute("aria-label", railNotifyButton.title);
    }
    if (pushIosHint) {
        pushIosHint.classList.toggle("hidden", !(isIosDevice() && !isStandaloneApp()));
    }
    if (pushToggleButton) {
        pushToggleButton.disabled = pushBusy || !supported;
        pushToggleButton.textContent = pushEnabled ? "Tắt thông báo" : "Bật thông báo";
    }
    if (pushStatusText) {
        if (message) pushStatusText.textContent = message;
        else if (!supported) {
            pushStatusText.textContent = isIosDevice() && !isStandaloneApp()
                ? "Hãy thêm KaratChat vào Màn hình chính để bật thông báo."
                : "Trình duyệt này chưa hỗ trợ thông báo đẩy.";
        } else if (Notification.permission === "denied") {
            pushStatusText.textContent = "Thông báo đang bị chặn trong cài đặt trình duyệt. Hãy cho phép KaratChat gửi thông báo rồi thử lại.";
        } else if (pushEnabled) {
            pushStatusText.textContent = "Đang bật: tin nhắn và cuộc gọi sẽ báo ngay cả khi đóng tab.";
        } else {
            pushStatusText.textContent = "Đang tắt: bật để nhận tin nhắn và cuộc gọi ngay cả khi đóng tab.";
        }
    }
}

async function ensurePushRegistration() {
    if (!pushSupported()) return null;
    if (!pushRegistration) {
        pushRegistration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    }
    await navigator.serviceWorker.ready;
    return pushRegistration;
}

async function syncPushSubscription() {
    // Đã cấp quyền từ trước: đăng ký lại cho tài khoản hiện tại
    // (đổi tài khoản trên cùng máy vẫn nhận đúng người).
    if (!pushSupported() || Notification.permission !== "granted" || !currentUsername) {
        pushEnabled = false;
        renderPushState();
        return;
    }
    try {
        const registration = await ensurePushRegistration();
        let subscription = await registration.pushManager.getSubscription();
        if (!subscription) {
            const data = await apiFetch("/push/vapid-public-key");
            subscription = await registration.pushManager.subscribe({
                userVisibleOnly: true,
                applicationServerKey: urlBase64ToUint8Array(data.public_key),
            });
        }
        await apiFetch("/push/subscriptions", {
            method: "POST",
            body: JSON.stringify(subscription.toJSON()),
        });
        pushEnabled = true;
    } catch (error) {
        console.error("Không đăng ký được thông báo đẩy:", error);
        pushEnabled = false;
    }
    renderPushState();
}

async function initPushAfterLogin() {
    renderPushState();
    // Đăng ký service worker sớm để app cài được vào màn hình chính,
    // kể cả khi chưa bật thông báo.
    ensurePushRegistration().catch(() => {});
    await syncPushSubscription();
}

async function enablePush() {
    if (!pushSupported()) {
        renderPushState();
        showToast(
            isIosDevice() && !isStandaloneApp()
                ? "Hãy thêm KaratChat vào Màn hình chính rồi mở lại để bật thông báo."
                : "Trình duyệt này chưa hỗ trợ thông báo đẩy.",
            "error",
        );
        return;
    }
    pushBusy = true;
    renderPushState("Đang bật thông báo…");
    try {
        await ensurePushRegistration().catch(() => null);
        const permission = await Notification.requestPermission();
        if (permission !== "granted") {
            pushEnabled = false;
            renderPushState();
            showToast("Bạn chưa cho phép thông báo. Bật lại bất cứ lúc nào ở chuông trên thanh trái.", "error");
            return;
        }
        await syncPushSubscription();
        if (pushEnabled) showToast("Đã bật thông báo đẩy. Tin nhắn và cuộc gọi sẽ báo ngay cả khi đóng tab.");
        else showToast("Chưa bật được thông báo, hãy thử lại sau ít phút.", "error");
    } finally {
        pushBusy = false;
        renderPushState();
    }
}

async function disablePush() {
    pushBusy = true;
    renderPushState("Đang tắt thông báo…");
    try {
        const registration = await ensurePushRegistration().catch(() => null);
        const subscription = await registration?.pushManager.getSubscription();
        if (subscription) {
            await apiFetch("/push/subscriptions", {
                method: "DELETE",
                body: JSON.stringify({ endpoint: subscription.endpoint }),
            }).catch(() => {});
            await subscription.unsubscribe().catch(() => {});
        }
        pushEnabled = false;
        showToast("Đã tắt thông báo đẩy trên thiết bị này.");
    } finally {
        pushBusy = false;
        renderPushState();
    }
}

async function togglePush() {
    if (pushBusy) return;
    if (pushEnabled) await disablePush();
    else await enablePush();
}

function unregisterPushOnSignOut() {
    // Hủy đăng ký phía máy chủ cho tài khoản sắp đăng xuất, để máy này
    // không còn nhận thông báo của tài khoản cũ. Giữ subscription trình
    // duyệt để đăng nhập lại bật nhanh.
    if (!pushSupported() || !accessToken) return;
    const token = accessToken;
    navigator.serviceWorker.getRegistration("/").then(async (registration) => {
        const subscription = await registration?.pushManager.getSubscription();
        if (!subscription) return;
        await fetch(`${API_URL}/push/subscriptions`, {
            method: "DELETE",
            keepalive: true,
            headers: {
                Authorization: `Bearer ${token}`,
                "Content-Type": "application/json",
            },
            body: JSON.stringify({ endpoint: subscription.endpoint }),
        }).catch(() => {});
    }).catch(() => {});
    pushEnabled = false;
}

railNotifyButton?.addEventListener("click", togglePush);
pushToggleButton?.addEventListener("click", togglePush);

// Bấm thông báo khi app đang mở: service worker gửi đường dẫn cần mở.
if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("message", (event) => {
        if (event.data?.type === "karatchat-open" && event.data.url) {
            pendingDeepLink = event.data.url;
            handlePendingDeepLink();
        }
    });
}

// ============================================================
// MỞ ĐÚNG CHỖ TỪ THÔNG BÁO (deep link ?open=...&room=...)
// ============================================================
let pendingDeepLink = location.search || "";

function handlePendingDeepLink(attempt = 0) {
    if (!pendingDeepLink || !currentUsername) return;
    const params = new URLSearchParams(
        pendingDeepLink.startsWith("?") ? pendingDeepLink : new URL(pendingDeepLink, location.origin).search,
    );
    const open = params.get("open");
    const room = params.get("room") || "";
    if (!open) { pendingDeepLink = ""; return; }
    const done = () => {
        pendingDeepLink = "";
        history.replaceState(null, "", location.pathname);
    };
    if (open === "feed") { openFeed(); done(); return; }
    if (open === "friends") { openContactsModal("friends"); done(); return; }
    if (open === "chat" && room) {
        if (room === GOLD_ROOM_ID) { switchGoldRoom(); done(); return; }
        if (room.startsWith("group_")) {
            const group = groups.find((item) => item.id === room);
            if (group) { switchGroupChat(group); done(); return; }
        } else if (room.startsWith("chat_")) {
            const rest = room.slice("chat_".length);
            let other = "";
            if (rest.startsWith(`${currentUsername}_`)) other = rest.slice(currentUsername.length + 1);
            else if (rest.endsWith(`_${currentUsername}`)) other = rest.slice(0, -(currentUsername.length + 1));
            if (other) {
                const known = users.find((user) => user.username === other);
                switchPrivateChat(other, known?.avatar_url || DEFAULT_AVATAR);
                done();
                return;
            }
        }
        // Danh sách nhóm/người chưa tải xong: thử lại vài lần.
        if (attempt < 20) setTimeout(() => handlePendingDeepLink(attempt + 1), 500);
        else done();
        return;
    }
    done();
}

// ============================================================
// KẾT BẠN + THEO DÕI — chấm đỏ, gợi ý, nút trên trang cá nhân
// ============================================================
const railFriendBadge = document.getElementById("rail-friend-badge");
const friendSuggestionsList = document.getElementById("friend-suggestions-list");
const profileFriendButton = document.getElementById("profile-friend-btn");
const profileFollowButton = document.getElementById("profile-follow-btn");
let profileRelationship = {};
let profileRelationshipUsername = "";

function updateFriendBadge(count) {
    if (!railFriendBadge) return;
    railFriendBadge.textContent = count > 9 ? "9+" : String(count || "");
    railFriendBadge.classList.toggle("hidden", !count);
}

async function refreshFriendBadge() {
    if (!currentUsername) return;
    try {
        const requests = await apiFetch("/friend-requests");
        updateFriendBadge(requests.length);
    } catch { /* chấm đỏ chỉ là phụ trợ */ }
}

async function loadFriendSuggestions() {
    if (!friendSuggestionsList || !currentUsername) return;
    try {
        const suggestions = await apiFetch("/friends/suggestions?limit=10");
        friendSuggestionsList.replaceChildren();
        if (!suggestions.length) {
            showFriendListMessage(friendSuggestionsList, "Chưa có gợi ý mới. Mọi người quen nhau hết rồi!");
            return;
        }
        for (const user of suggestions) {
            const item = createFriendItem(
                { ...user, username: user.display_name || user.username },
                [
                    {
                        label: "Kết bạn",
                        className: "friend-item-action primary",
                        onClick: async (button) => {
                            button.disabled = true;
                            try {
                                await apiFetch("/friends/request", {
                                    method: "POST",
                                    body: JSON.stringify({ username: user.username }),
                                });
                                button.textContent = "Đã gửi";
                                showToast(`Đã gửi lời mời kết bạn tới ${user.display_name || user.username}.`);
                            } catch (error) {
                                button.disabled = false;
                                showToast(error.message || "Không thể gửi lời mời kết bạn.", "error");
                            }
                        },
                    },
                    {
                        label: user.following ? "Đang theo dõi" : "Theo dõi",
                        onClick: async (button) => {
                            const following = button.textContent === "Đang theo dõi";
                            button.disabled = true;
                            try {
                                await apiFetch(`/follow/${encodeURIComponent(user.username)}`, {
                                    method: following ? "DELETE" : "POST",
                                });
                                button.textContent = following ? "Theo dõi" : "Đang theo dõi";
                            } catch (error) {
                                showToast(error.message || "Không thể cập nhật theo dõi.", "error");
                            } finally {
                                button.disabled = false;
                            }
                        },
                    },
                ],
                () => {
                    contactsModal?.classList.add("hidden");
                    openProfilePage(user.username);
                },
            );
            friendSuggestionsList.append(item);
        }
    } catch {
        showFriendListMessage(friendSuggestionsList, "Không thể tải gợi ý kết bạn.");
    }
}

function renderProfileRelationship(relationship, isMe, username) {
    profileRelationship = relationship || {};
    profileRelationshipUsername = username || "";
    const show = !isMe && Boolean(username);
    profileFriendButton?.classList.toggle("hidden", !show);
    profileFollowButton?.classList.toggle("hidden", !show);
    if (!show) return;
    const status = profileRelationship.friend_status || "none";
    if (profileFriendButton) {
        profileFriendButton.textContent =
            status === "friends" ? "✓ Bạn bè"
            : status === "outgoing" ? "Đã gửi lời mời · Hủy"
            : status === "incoming" ? "Chấp nhận kết bạn"
            : "➕ Kết bạn";
        profileFriendButton.classList.toggle("is-friend", status === "friends");
    }
    if (profileFollowButton) {
        profileFollowButton.textContent = profileRelationship.following
            ? "Đang theo dõi" : "Theo dõi";
        profileFollowButton.classList.toggle("is-following", Boolean(profileRelationship.following));
    }
}

profileFriendButton?.addEventListener("click", async () => {
    const username = profileRelationshipUsername;
    if (!username) return;
    const status = profileRelationship.friend_status || "none";
    profileFriendButton.disabled = true;
    try {
        if (status === "none") {
            await apiFetch("/friends/request", {
                method: "POST",
                body: JSON.stringify({ username }),
            });
            showToast("Đã gửi lời mời kết bạn.");
        } else if (status === "outgoing") {
            await apiFetch(`/friends/request/${encodeURIComponent(username)}`, { method: "DELETE" });
            showToast("Đã hủy lời mời kết bạn.");
        } else if (status === "incoming" && profileRelationship.request_id) {
            await apiFetch(
                `/friend-requests/${encodeURIComponent(profileRelationship.request_id)}/accept`,
                { method: "POST" },
            );
            showToast("Hai bạn đã trở thành bạn bè 🎉");
            refreshFriendBadge();
        } else if (status === "friends") {
            if (!window.confirm("Hủy kết bạn với người này?")) return;
            await apiFetch(`/friends/${encodeURIComponent(username)}`, { method: "DELETE" });
            showToast("Đã hủy kết bạn.");
        }
        await openProfilePage(username);
    } catch (error) {
        showToast(error.message || "Không thể cập nhật kết bạn.", "error");
    } finally {
        profileFriendButton.disabled = false;
    }
});

profileFollowButton?.addEventListener("click", async () => {
    const username = profileRelationshipUsername;
    if (!username) return;
    profileFollowButton.disabled = true;
    try {
        await apiFetch(`/follow/${encodeURIComponent(username)}`, {
            method: profileRelationship.following ? "DELETE" : "POST",
        });
        await openProfilePage(username);
    } catch (error) {
        showToast(error.message || "Không thể cập nhật theo dõi.", "error");
    } finally {
        profileFollowButton.disabled = false;
    }
});

function handleSocialRealtime(data) {
    if (!data || typeof data.type !== "string") return;
    if (data.type === "friend_request_new") {
        refreshFriendBadge();
        showToast("Bạn có lời mời kết bạn mới 💌 Bấm biểu tượng bạn bè để xem.");
        if (contactsModal && !contactsModal.classList.contains("hidden")) loadFriendLists();
    } else if (data.type === "friend_request_accepted") {
        showToast("Lời mời kết bạn của bạn đã được chấp nhận 🎉");
        if (contactsModal && !contactsModal.classList.contains("hidden")) loadFriendLists();
        if (isProfileOpen() && profilePageUsername === data.username) openProfilePage(data.username);
    } else if (data.type === "friend_request_cancelled" || data.type === "friend_removed") {
        refreshFriendBadge();
        if (isProfileOpen() && profilePageUsername === data.username) openProfilePage(data.username);
    } else if (data.type === "follow_new") {
        showToast("Có người vừa bắt đầu theo dõi bạn ✨");
        if (isProfileOpen() && profilePageUsername === currentUsername) openProfilePage(currentUsername);
    } else if (data.type === "gold_alert_triggered") {
        showToast("🔔 Giá vàng vừa chạm mốc cảnh báo của bạn! Bot đã nhắn riêng cho bạn.");
    }
}

// ============================================================
// VIDEO NGẮN KIỂU TIKTOK — đăng, phát tự động, xem dọc
// Giới hạn: tối đa 60 giây và 8 MB (MongoDB Atlas 512 MB).
// ============================================================
const MAX_FEED_VIDEO_BYTES = 8 * 1024 * 1024;
const MAX_FEED_VIDEO_SECONDS = 60;
const feedVideoInput = document.getElementById("feed-video-input");
const feedAddVideoButton = document.getElementById("feed-add-video-btn");
const feedRecordVideoButton = document.getElementById("feed-record-video-btn");
const feedComposerVideoPreview = document.getElementById("feed-composer-video-preview");
const feedVideoUrls = new Map();
let feedVideoRecorder = null;
let feedVideoRecordStream = null;
let feedVideoRecordChunks = [];
let feedVideoRecordStartedAt = 0;
let feedVideoRecordTimer = null;

async function feedVideoObjectUrl(post) {
    if (!feedVideoUrls.has(post.id)) {
        const promise = (async () => {
            const response = await fetch(`${API_BASE}${post.video_url}`, {
                headers: { Authorization: `Bearer ${accessToken}` },
            });
            if (!response.ok) throw new Error(`Tải video thất bại (${response.status}).`);
            return URL.createObjectURL(await response.blob());
        })();
        feedVideoUrls.set(post.id, promise);
    }
    return feedVideoUrls.get(post.id);
}

const feedVideoObserver = "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
        for (const entry of entries) {
            const video = entry.target;
            if (entry.isIntersecting && entry.intersectionRatio >= 0.55) {
                video.play().catch(() => {});
            } else {
                video.pause();
            }
        }
    }, { threshold: [0, 0.55, 1] })
    : null;

function createFeedVideoElement(post) {
    const wrap = document.createElement("div");
    wrap.className = "feed-video-wrap";
    const video = document.createElement("video");
    video.className = "feed-post-video";
    video.muted = true;
    video.loop = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.setAttribute("aria-label", "Video ngắn");
    if (post.poster_url) {
        fetch(`${API_BASE}${post.poster_url}`, {
            headers: { Authorization: `Bearer ${accessToken}` },
        }).then((response) => response.ok ? response.blob() : null)
            .then((blob) => { if (blob) video.poster = URL.createObjectURL(blob); })
            .catch(() => {});
    }
    feedVideoObjectUrl(post)
        .then((url) => { video.src = url; })
        .catch((error) => console.error("Không thể tải video:", error));
    const muteButton = document.createElement("button");
    muteButton.type = "button";
    muteButton.className = "feed-video-mute-btn";
    muteButton.textContent = "🔇";
    muteButton.title = "Bật tiếng";
    muteButton.setAttribute("aria-label", "Bật tiếng");
    muteButton.addEventListener("click", (event) => {
        event.stopPropagation();
        video.muted = !video.muted;
        muteButton.textContent = video.muted ? "🔇" : "🔊";
        muteButton.title = video.muted ? "Bật tiếng" : "Tắt tiếng";
        if (!video.muted) video.play().catch(() => {});
    });
    const reelButton = document.createElement("button");
    reelButton.type = "button";
    reelButton.className = "feed-video-reel-btn";
    reelButton.textContent = "🎬 Xem dọc";
    reelButton.title = "Xem video ngắn toàn màn hình";
    reelButton.addEventListener("click", (event) => {
        event.stopPropagation();
        openReels(post.id);
    });
    video.addEventListener("click", () => {
        if (video.paused) video.play().catch(() => {});
        else video.pause();
    });
    wrap.append(video, muteButton, reelButton);
    feedVideoObserver?.observe(video);
    return wrap;
}

function probeVideoBlob(blob) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(blob);
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.preload = "metadata";
        video.onloadedmetadata = () => resolve({ video, url, duration: video.duration });
        video.onerror = () => {
            URL.revokeObjectURL(url);
            reject(new Error("Không đọc được video đã chọn."));
        };
        video.src = url;
    });
}

async function extractVideoPoster(video) {
    try {
        await new Promise((resolve) => {
            const done = () => resolve();
            video.addEventListener("seeked", done, { once: true });
            setTimeout(done, 800);
            try { video.currentTime = Math.min(0.1, (video.duration || 1) / 2); }
            catch { resolve(); }
        });
        if (!video.videoWidth) return null;
        return await compressStoryImage(video, video.videoWidth, video.videoHeight);
    } catch {
        return null;
    }
}

async function acceptFeedVideoBlob(blob, knownDuration = 0) {
    if (blob.size > MAX_FEED_VIDEO_BYTES) {
        showToast("Video vượt quá giới hạn 8 MB. Hãy quay video ngắn hơn hoặc giảm chất lượng.", "error");
        return false;
    }
    setFeedComposerStatus("Đang xử lý video...");
    try {
        const { video, url, duration } = await probeVideoBlob(blob);
        const seconds = Number.isFinite(duration) && duration > 0 ? duration : knownDuration;
        if (seconds > MAX_FEED_VIDEO_SECONDS + 1) {
            URL.revokeObjectURL(url);
            setFeedComposerStatus("");
            showToast(`Video dài quá ${MAX_FEED_VIDEO_SECONDS} giây. Hãy chọn video ngắn hơn.`, "error");
            return false;
        }
        const poster = await extractVideoPoster(video);
        feedComposerVideoBlob = blob;
        feedComposerPosterBlob = poster;
        feedComposerVideoDuration = Math.round((seconds || 0) * 10) / 10;
        feedComposerBlob = null;
        if (feedComposerPreviewUrl) URL.revokeObjectURL(feedComposerPreviewUrl);
        feedComposerPreviewUrl = url;
        stopFeedCamera();
        feedComposerPreview?.classList.add("hidden");
        if (feedComposerVideoPreview) {
            feedComposerVideoPreview.src = url;
            feedComposerVideoPreview.classList.remove("hidden");
        }
        feedComposerPreviewWrap?.classList.remove("hidden");
        setFeedComposerStatus(
            `Video ${Math.round(seconds || 0)} giây · ${(blob.size / 1024 / 1024).toFixed(1)} MB — sẵn sàng đăng.`,
        );
        updateFeedPostButtonState();
        return true;
    } catch (error) {
        setFeedComposerStatus("");
        showToast(error.message || "Không thể đọc video đã chọn.", "error");
        return false;
    }
}

feedAddVideoButton?.addEventListener("click", () => feedVideoInput?.click());
feedVideoInput?.addEventListener("change", async () => {
    const file = feedVideoInput.files?.[0];
    feedVideoInput.value = "";
    if (!file) return;
    if (!/^video\/(mp4|webm|quicktime)$/.test(file.type)) {
        showToast("Chỉ nhận video MP4, WebM hoặc MOV.", "error");
        return;
    }
    await acceptFeedVideoBlob(file);
});

function stopFeedVideoRecording(discard = false) {
    if (feedVideoRecordTimer) clearInterval(feedVideoRecordTimer);
    feedVideoRecordTimer = null;
    if (feedVideoRecorder && feedVideoRecorder.state !== "inactive") {
        feedVideoRecorder._discard = discard;
        feedVideoRecorder.stop();
    }
    feedVideoRecordStream?.getTracks().forEach((track) => track.stop());
    feedVideoRecordStream = null;
    if (feedRecordVideoButton) {
        feedRecordVideoButton.querySelector("span").textContent = "Quay video";
        feedRecordVideoButton.classList.remove("is-recording");
    }
}

feedRecordVideoButton?.addEventListener("click", async () => {
    if (feedVideoRecorder && feedVideoRecorder.state === "recording") {
        stopFeedVideoRecording(false);
        return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
        showToast("Trình duyệt không hỗ trợ quay video hoặc trang chưa được mở qua HTTPS.", "error");
        return;
    }
    try {
        feedVideoRecordStream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "environment", width: { ideal: 720 }, height: { ideal: 1280 } },
            audio: true,
        });
        if (feedCameraPreview) {
            feedCameraPreview.srcObject = feedVideoRecordStream;
            feedCameraPreview.muted = true;
            await feedCameraPreview.play();
            feedCameraPreview.classList.remove("hidden");
        }
        const mimeType = [
            "video/webm;codecs=vp9,opus",
            "video/webm;codecs=vp8,opus",
            "video/webm",
            "video/mp4",
        ].find((type) => MediaRecorder.isTypeSupported(type)) || "";
        feedVideoRecorder = new MediaRecorder(feedVideoRecordStream, {
            ...(mimeType ? { mimeType } : {}),
            videoBitsPerSecond: 800_000,
            audioBitsPerSecond: 64_000,
        });
        feedVideoRecordChunks = [];
        feedVideoRecorder.ondataavailable = (event) => {
            if (event.data?.size) feedVideoRecordChunks.push(event.data);
        };
        feedVideoRecorder.onstop = async () => {
            const discard = feedVideoRecorder._discard;
            const seconds = (Date.now() - feedVideoRecordStartedAt) / 1000;
            const type = (feedVideoRecorder.mimeType || "video/webm").split(";")[0];
            const blob = new Blob(feedVideoRecordChunks, { type });
            feedVideoRecorder = null;
            feedCameraPreview?.classList.add("hidden");
            if (feedCameraPreview) feedCameraPreview.srcObject = null;
            if (!discard && blob.size) await acceptFeedVideoBlob(blob, seconds);
        };
        feedVideoRecordStartedAt = Date.now();
        feedVideoRecorder.start(250);
        feedRecordVideoButton.classList.add("is-recording");
        const label = feedRecordVideoButton.querySelector("span");
        const tick = () => {
            const elapsed = Math.floor((Date.now() - feedVideoRecordStartedAt) / 1000);
            label.textContent = `Dừng quay (${elapsed}s/${MAX_FEED_VIDEO_SECONDS}s)`;
            if (elapsed >= MAX_FEED_VIDEO_SECONDS) stopFeedVideoRecording(false);
        };
        tick();
        feedVideoRecordTimer = setInterval(tick, 500);
        setFeedComposerStatus("Đang quay video ngắn… bấm Dừng quay khi xong.");
    } catch (error) {
        stopFeedVideoRecording(true);
        showToast("Không thể mở camera/micro. Hãy kiểm tra quyền truy cập và thử lại.", "error");
    }
});

// ---------- Trình xem video ngắn dọc kiểu TikTok ----------
const reelOverlay = document.getElementById("reel-overlay");
const reelTrack = document.getElementById("reel-track");
const reelEmpty = document.getElementById("reel-empty");
let reelObserver = null;

function collectReelPosts() {
    const posts = new Map();
    for (const entry of [...feedEntries.values(), ...profileEntries.values()]) {
        if (entry.post.has_video) posts.set(entry.post.id, entry);
    }
    return [...posts.values()];
}

async function openReels(startPostId = "") {
    if (!reelOverlay || !reelTrack) return;
    let entries = collectReelPosts();
    if (!entries.length && !feedLoadedOnce) {
        await loadFeed(true);
        entries = collectReelPosts();
    }
    reelTrack.replaceChildren();
    reelEmpty?.classList.toggle("hidden", entries.length > 0);
    for (const entry of entries) {
        const post = entry.post;
        const slide = document.createElement("section");
        slide.className = "reel-slide";
        slide.dataset.postId = post.id;
        const video = document.createElement("video");
        video.className = "reel-video";
        video.muted = true;
        video.loop = true;
        video.playsInline = true;
        video.preload = "metadata";
        feedVideoObjectUrl(post).then((url) => { video.src = url; }).catch(() => {});
        video.addEventListener("click", () => {
            video.muted = !video.muted;
            if (!video.muted) video.play().catch(() => {});
            showToast(video.muted ? "Đã tắt tiếng video." : "Đã bật tiếng video.");
        });
        const meta = document.createElement("div");
        meta.className = "reel-meta";
        const author = document.createElement("strong");
        author.textContent = post.display_name || post.username;
        author.setAttribute("data-no-i18n", "");
        const caption = document.createElement("p");
        caption.textContent = post.caption || "";
        caption.setAttribute("data-no-i18n", "");
        const hint = document.createElement("small");
        hint.textContent = "Bấm vào video để bật/tắt tiếng · vuốt để xem video khác";
        meta.append(author, caption, hint);
        const actions = document.createElement("div");
        actions.className = "reel-actions";
        const likeButton = document.createElement("button");
        likeButton.type = "button";
        likeButton.className = "reel-action-btn";
        likeButton.innerHTML = "<span>❤️</span><small>Yêu</small>";
        likeButton.addEventListener("click", () => setFeedReaction(entry, "love"));
        const commentButton = document.createElement("button");
        commentButton.type = "button";
        commentButton.className = "reel-action-btn";
        commentButton.innerHTML = "<span>💬</span><small>Bình luận</small>";
        commentButton.addEventListener("click", () => {
            closeReels();
            openFeed();
            toggleFeedComments(entry, true);
            entry.card.scrollIntoView({ behavior: "smooth", block: "center" });
        });
        actions.append(likeButton, commentButton);
        slide.append(video, meta, actions);
        reelTrack.append(slide);
    }
    reelOverlay.classList.remove("hidden");
    reelObserver?.disconnect();
    reelObserver = new IntersectionObserver((observed) => {
        for (const item of observed) {
            const video = item.target.querySelector("video");
            if (!video) continue;
            if (item.isIntersecting && item.intersectionRatio >= 0.6) {
                video.play().catch(() => {});
            } else {
                video.pause();
            }
        }
    }, { root: reelTrack, threshold: [0, 0.6, 1] });
    reelTrack.querySelectorAll(".reel-slide").forEach((slide) => reelObserver.observe(slide));
    const startSlide = startPostId
        ? reelTrack.querySelector(`[data-post-id="${startPostId}"]`)
        : reelTrack.querySelector(".reel-slide");
    startSlide?.scrollIntoView({ block: "start" });
}

function closeReels() {
    if (!reelOverlay || reelOverlay.classList.contains("hidden")) return;
    reelTrack?.querySelectorAll("video").forEach((video) => video.pause());
    reelObserver?.disconnect();
    reelOverlay.classList.add("hidden");
}

function scrollReel(direction) {
    if (!reelTrack) return;
    reelTrack.scrollBy({ top: direction * reelTrack.clientHeight, behavior: "smooth" });
}

document.getElementById("feed-reels-btn")?.addEventListener("click", () => openReels());
document.getElementById("reel-close-btn")?.addEventListener("click", closeReels);
document.getElementById("reel-prev-btn")?.addEventListener("click", () => scrollReel(-1));
document.getElementById("reel-next-btn")?.addEventListener("click", () => scrollReel(1));
document.addEventListener("keydown", (event) => {
    if (!reelOverlay || reelOverlay.classList.contains("hidden")) return;
    if (event.key === "Escape") closeReels();
    if (event.key === "ArrowDown") scrollReel(1);
    if (event.key === "ArrowUp") scrollReel(-1);
});

// ============================================================
// CẢNH BÁO GIÁ VÀNG CÁ NHÂN — đặt mốc, quản lý danh sách
// ============================================================
const goldAlertModal = document.getElementById("gold-alert-modal");
const goldAlertList = document.getElementById("gold-alert-list");
const goldAlertStatus = document.getElementById("gold-alert-status");
const goldAlertCurrent = document.getElementById("gold-alert-current");

function formatGoldPrice(value) {
    return `$${Number(value || 0).toLocaleString("en-US", {
        minimumFractionDigits: 2, maximumFractionDigits: 2,
    })}`;
}

async function loadGoldAlerts() {
    if (!goldAlertList) return;
    try {
        const [data, ticker] = await Promise.all([
            apiFetch("/gold/alerts"),
            apiFetch("/gold/ticker").catch(() => null),
        ]);
        if (goldAlertCurrent) {
            goldAlertCurrent.textContent = ticker?.available
                ? `Giá GC=F hiện tại: ${formatGoldPrice(ticker.price)}`
                : "Chưa lấy được giá hiện tại, cảnh báo vẫn được lưu.";
            const priceInput = document.getElementById("gold-alert-price");
            if (ticker?.available && priceInput && !priceInput.value) {
                priceInput.value = Math.round(ticker.price);
            }
        }
        goldAlertList.replaceChildren();
        if (!data.alerts.length) {
            const empty = document.createElement("p");
            empty.className = "friend-list-empty";
            empty.textContent = "Chưa có cảnh báo nào. Đặt mốc đầu tiên ở trên nhé!";
            goldAlertList.append(empty);
            return;
        }
        for (const alert of data.alerts) {
            const item = document.createElement("article");
            item.className = `gold-alert-item${alert.active ? "" : " is-off"}`;
            const info = document.createElement("div");
            info.className = "gold-alert-info";
            const title = document.createElement("strong");
            title.textContent = alert.direction === "above"
                ? `Chạm lên ${formatGoldPrice(alert.target_price)}`
                : `Chạm xuống ${formatGoldPrice(alert.target_price)}`;
            const detail = document.createElement("small");
            detail.textContent = [
                alert.active ? "Đang bật" : "Đang tắt",
                alert.repeat ? "lặp lại" : "một lần",
                alert.triggered_at ? "đã kích hoạt" : "",
            ].filter(Boolean).join(" · ");
            info.append(title, detail);
            const toggle = document.createElement("button");
            toggle.type = "button";
            toggle.className = "friend-item-action";
            toggle.textContent = alert.active ? "Tắt" : "Bật";
            toggle.addEventListener("click", async () => {
                toggle.disabled = true;
                try {
                    await apiFetch(`/gold/alerts/${encodeURIComponent(alert.id)}/toggle`, { method: "POST" });
                    await loadGoldAlerts();
                } catch (error) {
                    showToast(error.message || "Không thể cập nhật cảnh báo.", "error");
                    toggle.disabled = false;
                }
            });
            const remove = document.createElement("button");
            remove.type = "button";
            remove.className = "friend-item-action";
            remove.textContent = "Xóa";
            remove.addEventListener("click", async () => {
                remove.disabled = true;
                try {
                    await apiFetch(`/gold/alerts/${encodeURIComponent(alert.id)}`, { method: "DELETE" });
                    await loadGoldAlerts();
                } catch (error) {
                    showToast(error.message || "Không thể xóa cảnh báo.", "error");
                    remove.disabled = false;
                }
            });
            item.append(info, toggle, remove);
            goldAlertList.append(item);
        }
    } catch (error) {
        if (goldAlertStatus) goldAlertStatus.textContent = error.message || "Không thể tải cảnh báo.";
    }
}

document.getElementById("rail-gold-alert-btn")?.addEventListener("click", () => {
    goldAlertModal?.classList.remove("hidden");
    if (goldAlertStatus) goldAlertStatus.textContent = "";
    loadGoldAlerts();
});
document.getElementById("gold-alert-close-btn")?.addEventListener("click", () => {
    goldAlertModal?.classList.add("hidden");
});
goldAlertModal?.addEventListener("click", (event) => {
    if (event.target === goldAlertModal) goldAlertModal.classList.add("hidden");
});
document.getElementById("gold-alert-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const direction = document.getElementById("gold-alert-direction")?.value || "above";
    const price = Number(document.getElementById("gold-alert-price")?.value || 0);
    const repeat = Boolean(document.getElementById("gold-alert-repeat")?.checked);
    if (!price || price <= 0) {
        if (goldAlertStatus) goldAlertStatus.textContent = "Hãy nhập mốc giá hợp lệ.";
        return;
    }
    try {
        await apiFetch("/gold/alerts", {
            method: "POST",
            body: JSON.stringify({
                symbol: "GC=F", direction, target_price: price, repeat,
            }),
        });
        if (goldAlertStatus) {
            goldAlertStatus.textContent = "Đã tạo cảnh báo. Bot sẽ nhắn riêng và đẩy thông báo khi giá chạm mốc.";
        }
        await loadGoldAlerts();
    } catch (error) {
        if (goldAlertStatus) goldAlertStatus.textContent = error.message || "Không thể tạo cảnh báo.";
    }
});
