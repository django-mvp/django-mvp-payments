### Fixed

- Signing in after choosing a plan brings the person back to that plan. A session that ended before "Choose" was pressed used to end on a blank page with a 405, a `LOGIN_URL` with a query string lost where to go next, and the checkout address now redirects a GET to the plans page. The chosen plan's card says "Your choice" in words, and its button says so to a screen reader, instead of marking it by colour alone.
