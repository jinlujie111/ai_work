const api = require('../../services/api');
const quota = require('../../utils/quota');
const goalNav = require('../../utils/goalNav');

Page({
  data: {
    keyword: '',
    domain: 'all',
    categories: [{ key: 'all', label: '全部', count: 0 }],
    items: [],
    skeletons: [1, 2, 3],
    usingId: 0,
    loading: false
  },

  onShow() {
    if (typeof this.getTabBar === 'function' && this.getTabBar()) {
      this.getTabBar().setData({ selected: 3 });
    }
    this.refresh();
  },

  onSearch(e) {
    this.setData({ keyword: e.detail.value || '' });
  },

  onDomain(e) {
    const domain = e.currentTarget.dataset.domain || 'all';
    if (domain === this.data.domain) return;
    this.setData({ domain });
    this.refresh();
  },

  onRefresh() {
    this.refresh();
  },

  refresh() {
    const q = (this.data.keyword || '').trim();
    const domain = this.data.domain === 'all' ? '' : this.data.domain;
    let url = `/api/market?q=${encodeURIComponent(q)}`;
    if (domain) url += `&domain=${encodeURIComponent(domain)}`;
    this.setData({ loading: true });
    api
      .ensureLogin()
      .then(() => api.request({ url }))
      .then((data) => {
        const cats = (data.categories || []).map((c) => ({
          key: c.key,
          label: c.label || c.key,
          count: c.count || 0
        }));
        const total = cats.reduce((s, c) => s + (c.count || 0), 0);
        this.setData({
          loading: false,
          categories: [{ key: 'all', label: '全部', count: total }, ...cats],
          items: (data.items || []).map((it) => ({
            id: it.id,
            title: it.title,
            domain: it.domain || 'generic',
            domainLabel: it.domain_label || it.domainLabel || '综合',
            overview: String(it.skill_overview || '').replace(/\s+/g, ' ').trim(),
            moduleCount: it.module_count || 0,
            estimatedDays: it.estimated_days || 0,
            useCount: it.use_count || 0,
            owned: !!it.owned,
            ownedGoalId: it.owned_goal_id || 0,
            ownedStatus: it.owned_status || ''
          }))
        });
      })
      .catch((err) => {
        this.setData({ loading: false });
        wx.showToast({ title: err.message || '加载失败', icon: 'none' });
      });
  },

  onOpen(e) {
    const id = e.currentTarget.dataset.id;
    if (!id) return;
    wx.navigateTo({ url: `/pages/market-detail/market-detail?id=${id}` });
  },

  onOpenOwned(e) {
    const id = e.currentTarget.dataset.goalId;
    const status = (e.currentTarget.dataset.status || '').toLowerCase();
    if (!id) return;
    if (status === 'planning') {
      wx.navigateTo({ url: `/pages/plan-confirm/plan-confirm?id=${id}` });
      return;
    }
    wx.navigateTo({ url: `/pages/goal-detail/goal-detail?id=${id}` });
  },

  onUse(e) {
    this._use(e.currentTarget.dataset.id);
  },

  _use(id) {
    if (!id || this.data.usingId) return;
    this.setData({ usingId: id });
    wx.showLoading({ title: '生成草案', mask: true });
    api
      .request({
        url: `/api/market/${id}/use`,
        method: 'POST'
      })
      .then((draft) => {
        wx.hideLoading();
        this.setData({ usingId: 0 });
        goalNav.openDraftOrGoal(draft, { redirect: false });
      })
      .catch((err) => {
        wx.hideLoading();
        this.setData({ usingId: 0 });
        if (quota.handleQuotaError(err)) return;
        wx.showToast({ title: err.message || '选用失败', icon: 'none' });
      });
  }
});
