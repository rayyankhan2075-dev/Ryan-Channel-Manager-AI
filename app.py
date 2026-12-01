
import streamlit as st

st.set_page_config(
    page_title="RYAN CHANNEL MANAGER AI",
    page_icon="🎯",
    layout="wide"
)

st.title("🎯 RYAN CHANNEL MANAGER AI")
st.caption("Your Two-Channel AI Management Studio")

st.sidebar.title("MAIN MENU")

section = st.sidebar.radio(
    "Select Section",
    [
        "Dashboard",
        "RYAN FINANCE",
        "RYAN PSYCHOLOGY",
        "Daily Channel Audit",
        "Warnings & Approvals",
        "Thumbnail Analysis",
        "All Prompts Library",
        "Performance History",
        "Settings & Connections"
    ]
)

if section == "Dashboard":
    st.header("🏠 Main Dashboard")
    st.write("Manage both YouTube channels from one place.")

    col1, col2 = st.columns(2)

    with col1:
        st.subheader("💰 RYAN FINANCE")
        st.info("Finance channel workspace")

    with col2:
        st.subheader("🧠 RYAN PSYCHOLOGY")
        st.info("Psychology channel workspace")

    st.divider()
    st.subheader("Daily Activity")
    st.write("Your channel reports and pending approvals will appear here.")

elif section == "RYAN FINANCE":
    st.header("💰 RYAN FINANCE")
    st.write("Finance content creation and channel management.")

    st.info("Topic Finder, Script, Visual Prompts, SEO and Thumbnail tools will be added here.")

elif section == "RYAN PSYCHOLOGY":
    st.header("🧠 RYAN PSYCHOLOGY")
    st.write("Psychology content creation and channel management.")

    st.info("Topic Finder, Script, Visual Prompts, SEO and Thumbnail tools will be added here.")

elif section == "Daily Channel Audit":
    st.header("🔍 Daily Channel Audit")
    st.info("Daily channel performance analysis will be added here.")

elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")
    st.warning("No YouTube changes will be made without your approval.")

elif section == "Thumbnail Analysis":
    st.header("🖼️ Thumbnail Analysis")
    st.info("Thumbnail review tools will be added here.")

elif section == "All Prompts Library":
    st.header("📚 All Prompts Library")
    st.info("Your saved Finance and Psychology prompts will be stored here.")

elif section == "Performance History":
    st.header("📈 Performance History")
    st.info("Historical channel performance will be shown here.")

elif section == "Settings & Connections":
    st.header("⚙️ Settings & Connections")
    st.write("YouTube and AI API connections will be configured here.")
