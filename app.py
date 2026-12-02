    st.header("📊 Daily Channel Audit")
    st.write("Fetch current channel performance and save a daily snapshot.")
    st.warning(
        "This audit only reads YouTube data. It does not change your videos "
        "or channel settings."
    )
    if st.button("RUN DAILY AUDIT — BOTH CHANNELS",
                 type="primary", use_container_width=True):
        for channel_key in CHANNELS:
            try:
                with st.spinner(f"Auditing {CHANNELS[channel_key]}..."):
                    result = run_channel_audit(channel_key)
                    st.session_state.audit_results[channel_key] = result
                st.success(f'{CHANNELS[channel_key]} audit completed and saved.')
            except Exception as exc:
                st.error(f'{CHANNELS[channel_key]} audit failed: {exc}')
    for channel_key in CHANNELS:
        audit = st.session_state.audit_results.get(channel_key)
        if audit:
            st.divider()
            display_audit(audit)


elif section == "Video Performance Analysis":
    st.header("🎬 Video Performance Analysis")
    st.write("Analyze the latest videos using views, likes and comments.")
    st.warning(
        "This section only reads public video statistics. It does not edit videos."
    )
    if st.button("ANALYZE BOTH CHANNELS",
                 type="primary", use_container_width=True):
        for channel_key in CHANNELS:
            try:
                with st.spinner(f'Analyzing {CHANNELS[channel_key]} videos...'):
                    result = run_video_analysis(channel_key)
                    st.session_state.video_analysis_results[channel_key] = result
                st.success(f'{CHANNELS[channel_key]} analysis completed.')
            except Exception as exc:
                st.error(f'{CHANNELS[channel_key]} analysis failed: {exc}')
    for channel_key in CHANNELS:
        analysis = st.session_state.video_analysis_results.get(channel_key)
        if analysis:
            st.divider()
            display_video_analysis(analysis)


elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")
    st.warning("No YouTube changes will be made without your explicit approval.")
    st.info(
        "Recommendations are advisory. Thumbnail changes require a separate "
        "video-specific approval in Thumbnail Manager."
    )


elif section == "Thumbnail Manager":
    st.header("🖼️ Thumbnail Manager")
    st.caption("Manage thumbnails for both YouTube channels.")
    tab1, tab2 = st.tabs(["💰 RYAN FINANCE", "🧠 RYAN PSYCHOLOGY"])
    with tab1:
        display_thumbnail_manager("finance")
    with tab2:
        display_thumbnail_manager("psychology")


elif section == "All Prompts Library":
    st.header("All Prompts Library")
    st.info("Your prompt library will be added in a later step.")


elif section == "Performance History":
    st.header("📈 Performance History")
    try:
        history = supabase.table("daily_audit_history").select(
            "*"
        ).order("audit_date", desc=True).limit(50).execute()
        if history.data:
            for item in history.data:
                st.write(
                    f'**{CHANNELS.get(item["channel_key"], item["channel_key"])}** '
                    f'— {item["audit_date"]}'
                )
                c1, c2, c3 = st.columns(3)
                c1.metric("Subscribers", f'{int(item.get("subscribers", 0)):,}')
                c2.metric("Views", f'{int(item.get("total_views", 0)):,}')
                c3.metric("Videos", f'{int(item.get("video_count", 0)):,}')
                st.divider()
        else:
            st.info("No audit history yet. Run your first Daily Channel Audit.")
    except Exception as exc:
        st.error(f"Could not load performance history: {exc}")


elif section == "Settings & Connections":
    st.header("⚙️ Settings & Connections")
    st.subheader("RYAN FINANCE")
    connect_button("finance")
    show_channel("finance")
    st.divider()
    st.subheader("RYAN PSYCHOLOGY")
    connect_button("psychology")
    show_channel("psychology")
