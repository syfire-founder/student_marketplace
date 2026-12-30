from .bluu_requests import BluuUpdatesView, BluuRequestsView, BluuRequestCancelView, BluuBusinessRequestsView, BluuConnectView
from .admin_campus_locations import SchoolLocationsView
from .admin_school_directory import SchoolAdminDirectoryView
from .admin_schools import SuperAdminSchoolsView, SuperAdminSchoolDetailView
from .admin_moderation import SuperAdminReportsView
from django.urls import path
from rest_framework.routers import DefaultRouter
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include



from .admin_businesses import SuperAdminBusinessesView
from .admin_listings import SuperAdminListingsView
from .views import (
    CategoryListView,
    RegisterView,
    ProductViewSet,
    ListingImageViewSet,
    BusinessProfileViewSet,
    CategoryListCreateView,
    CategoryRetrieveUpdateDestroyView,
    SchoolViewSet,
    CampusLocationViewSet,
    UserProfileView,
    ReviewViewSet,
    BusinessDashboardView,
    ConversationViewSet,
    MessageViewSet,
    ProductFavoriteViewSet,
    BusinessFollowViewSet,
    CommunityViewSet,
    CommunityPostViewSet,
    NotificationViewSet,
    UnreadNotificationCountView,
    SearchView,
    HomeFeedView,
    RecentlyViewedView,
    RecentlyViewedBusinessesView,
    ReportViewSet,
    BusinessModerationViewSet,
    RegularLoginView,
    AdminLoginView,
    SessionView,
    AdminManagementViewSet,
    AdminAnalyticsView,
    AppVisitView,
    VerifyRegistrationView,
    ResendRegistrationCodeView,
    PasswordResetRequestView,
    PasswordResetConfirmView,
)
from .admin_directory import SuperAdminUsersView
#BusinessProfileListCreateView
#BusinessProfileDetailView,

router = DefaultRouter()
router.register(r'products', ProductViewSet, basename='product')
router.register(r'listing-images', ListingImageViewSet, basename='listing-images')
router.register(r'businessprofiles', BusinessProfileViewSet, basename='businessprofile')
router.register(r'schools', SchoolViewSet, basename='school')
router.register(
    r'campus-locations',
    CampusLocationViewSet,
    basename='campus-location',
)
router.register(
    r"reviews",
    ReviewViewSet,
    basename="review"
)
router.register(
    r"conversations",
    ConversationViewSet,
    basename="conversation"
)

router.register(
    r"messages",
    MessageViewSet,
    basename="message"
)

router.register(
    r"product-favorites",
    ProductFavoriteViewSet,
    basename="product-favorite"
)

router.register(
    r"business-follows",
    BusinessFollowViewSet,
    basename="business-follow"
)
router.register(
    r"communities",
    CommunityViewSet,
    basename="community",
)
router.register(
    r"community-posts",
    CommunityPostViewSet,
    basename="community-post",
)
router.register(
    r"notifications",
    NotificationViewSet,
    basename="notification"
)
router.register(
    r"business-moderation",
    BusinessModerationViewSet,
    basename="business-moderation",
)
router.register(
    r"reports",
    ReportViewSet,
    basename="report"
)
router.register(
    r"admins",
    AdminManagementViewSet,
    basename="admin-management"
)
urlpatterns = [
    path('bluu/updates/', BluuUpdatesView.as_view()),
    path('bluu/requests/', BluuRequestsView.as_view()),
    path('bluu/requests/<int:pk>/cancel/', BluuRequestCancelView.as_view()),
    path('bluu/business-requests/', BluuBusinessRequestsView.as_view()),
    path('bluu/business-requests/<int:pk>/', BluuBusinessRequestsView.as_view()),
    path('bluu/connect/<int:pk>/', BluuConnectView.as_view()),
    path('auth/register/', RegisterView.as_view(), name='register'),
    path('auth/verify-registration/', VerifyRegistrationView.as_view(), name='verify-registration'),
    path('auth/resend-registration-code/', ResendRegistrationCodeView.as_view(), name='resend-registration-code'),
    path('auth/password-reset/', PasswordResetRequestView.as_view(), name='password-reset'),
    path('auth/password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password-reset-confirm'),
    path('auth/login/', RegularLoginView.as_view(), name='login'),
    path('auth/admin-login/', AdminLoginView.as_view(), name='admin-login'),
    path('auth/session/', SessionView.as_view(), name='session'),
    path('school-admin-directory/', SchoolAdminDirectoryView.as_view(), name='school-admin-directory'),
    path('admin-schools/<int:school_id>/locations/', SchoolLocationsView.as_view(), name='school-locations'),
    path('admin-schools/<int:school_id>/locations/<int:pk>/', SchoolLocationsView.as_view(), name='school-location-detail'),
    path('admin-schools/', SuperAdminSchoolsView.as_view(), name='admin-schools'),
    path('admin-schools/<int:pk>/', SuperAdminSchoolDetailView.as_view(), name='admin-school-detail'),
    path('admin-moderation/', SuperAdminReportsView.as_view(), name='admin-moderation'),
    path('admin-listings/', SuperAdminListingsView.as_view(), name='admin-listings'),
    path('admin-businesses/', SuperAdminBusinessesView.as_view(), name='admin-businesses'),
    path('admin-users/', SuperAdminUsersView.as_view(), name='admin-users'),
    path('admin-analytics/', AdminAnalyticsView.as_view(), name='admin-analytics'),
    path('app-visits/', AppVisitView.as_view(), name='app-visits'),

    path(
    "notifications/unread-count/",
    UnreadNotificationCountView.as_view(),
),

    path('categories/', CategoryListCreateView.as_view(), name='category-list-create'),
    path('', include(router.urls)),

    path(
    "categories/<int:pk>/",
    CategoryRetrieveUpdateDestroyView.as_view(),
    name="category-detail",
),
    
    path(
    "profile/",
    UserProfileView.as_view(),
    name="user-profile",
),

    path(
    "business-dashboard/",
    BusinessDashboardView.as_view(),
),
    
    path(
    "search/",
    SearchView.as_view(),
    name="search",
),
    
    path(
    "feed/",
    HomeFeedView.as_view(),
),

    path(
    "recently-viewed/",
    RecentlyViewedView.as_view(),
),
    path(
    "recently-viewed-businesses/",
    RecentlyViewedBusinessesView.as_view(),
),
]

    #path('businesses/', BusinessProfileListCreateView.as_view(), name='business-list-create'),
    #path('businesses/<int:pk>/', BusinessProfileDetailView.as_view(), name='business-detail'),

if settings.DEBUG:urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
