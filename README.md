# RGVB WhatsApp backend

Run one persistent instance with one worker. Install with `pip install -r requirements.txt` and run `uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1`. Use HTTPS for /webhook. Run offline tests with `python -m unittest`.

## Hosting settings

- Keep VERIFY_TOKEN, ACCESS_TOKEN, PHONE_NUMBER_ID and GEMINI_API_KEY. Set APP_SECRET to the Meta app secret for signed webhooks. Set GEMINI_MODEL to an available image-capable Gemini model supporting JSON and the chat thinking settings.
- Set FIREBASE_PROJECT_ID=nexus-pos-817c3. Use a dedicated runtime identity with Firestore read permission (e.g. roles/datastore.viewer, which grants database-wide reads). Prefer an attached identity. Otherwise mount credentials privately and set GOOGLE_APPLICATION_CREDENTIALS to the mounted path. Never commit credentials.
- Set ORDER_DB to a writable SQLite file on a private persistent volume. Restrict access and define retention for customer phone numbers and orders. Drafts expire after 30 minutes. Duplicate IDs expire after eight days. Do not scale to multiple replicas.
- Check the default Firestore database for inventory documents. Verify an edit made in the POS appears there. The repository rules mention inventory_overrides instead of inventory. Check deployed permissions for authorized POS staff if writes fail. Do not enable public access. Local-only edits cannot sync.
- The listener reads the full collection at startup of the first lookup, then receives changes. Matched products are read again for complete quotes and confirmations. Reads incur costs. Exact names, English/Marathi aliases, search keys and barcodes are supported. Use price, unit and unit_rates. Stock is neither checked nor reserved.
- Customer photos and text are processed by Gemini. Inform customers before use. Corrections replace the whole list. Only a separate explicit confirmation submits a draft.
- Owner destination is +91 7350614455. Ensure it can receive messages from the sending business number and has opted in. For notifications outside an open WhatsApp service window configure OWNER_TEMPLATE and OWNER_LANGUAGE using an approved template with two positional body parameters (customer phone, single-line order summary). Test template length limits. Without these settings the bot sends free-form text.
- Meta API acceptance does not verify delivery. Check WhatsApp delivery logs and reconcile pending rows in the orders table manually before resending. No automatic retries. Background tasks can be lost on host shutdown.

## Before launch

Use a test sender and recipient first. Check a known rate, send a real list photo, verify every quantity, change a price in the POS, reply YES and verify repricing. Confirm again and check receipt on the shop device. Test NO and an unreadable list. Keep the production webhook disconnected until verified.
