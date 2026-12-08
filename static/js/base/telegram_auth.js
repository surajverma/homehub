
(function () {
    const tg = window.Telegram?.WebApp;

    window.HomeHubTelegramAuthenticated = false;
    window.HomeHubTelegramAuthRequired = !!(tg && tg.initData);

    window.HomeHubTelegramAuthReady = (async function () {
        if (!tg || !tg.initData) {
            return true;
        }

        tg.ready();

        try {
            const response = await fetch('/auth/telegram', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    initData: tg.initData
                })
            });

            const data = await response.json();

            if (!response.ok || !data.ok || !data.user) {
                throw new Error(
                    data.error || 'Telegram authentication failed'
                );
            }

            // Used only for displaying the authenticated user's name.
            // The server session remains the source of identity.
            localStorage.setItem('username', data.user);

            window.HomeHubTelegramAuthenticated = true;

            // If Telegram authentication happened on the login page,
            // redirect to the HomeHub main page.
            if (window.location.pathname === '/login') {
                window.location.replace('/');
            }

            return true;

        } catch (error) {
            console.error('Telegram auth error:', error);
            return false;
        }
    })();
})();
