from django.urls import path
from . import views
from .libby import views as libby_views

urlpatterns =[
    path('addBook/', views.add_books, name='add_book'),
    path('getBooks/', views.get_books, name='get_books'),
    path('getRecommendations/', views.get_recommendations, name='get_recommendations'),
    path('editBook/', views.edit_book, name='edit_book'),
    path('removeBook/', views.remove_book, name='remove_book'),
    path('addCopy/', views.add_copy, name='add_copy'),
    path('editCopy/', views.edit_copy, name='edit_copy'),
    path('removeCopy/', views.remove_copy, name='remove_copy'),
    path('borrowBook/', views.borrow_book, name='borrow_book'),
    path('getUserBorrowedBooks/', views.get_user_borrowed_books, name='get_user_borrowed_books'),
    path('getAllBorrowedBooks/', views.get_all_borrowed_books, name='get_all_borrowed_books'),
    path('exportBorrowedBooksCSV/', views.export_borrowed_books_csv, name='export_borrowed_books_csv'),
    path('acceptBorrowedBook/', views.accept_borrowed_book, name='accept_borrowed_book'),
    path('returnBook/', views.return_book, name='return_book'),
    path('cancelBorrowedBook/', views.cancel_borrowed_book, name='cancel_borrowed_book'),
    path('reserveRoom/', views.reserve_room, name='reserve_room'),
    path('acceptReservedRoom/', views.accept_reserved_room, name='accept_reserved_room'),
    path('cancelReservedRoom/', views.cancel_reserved_room, name='cancel_reserved_room'),
    path('getAllReservedRooms/', views.get_all_reserved_rooms, name='get_all_reserved_rooms'),
    path('getUserReservedRooms/', views.get_user_reserved_rooms, name='get_user_reserved_rooms'),
    path('recordAttendance/',views.record_attendance, name='record_attendance'),
    path('getCirculationDashboard/', views.get_circulation_dashboard, name='get_circulation_dashboard'),
    path('getInventoryDashboard/', views.get_inventory_dashboard, name='get_inventory_dashboard'),
    path('getBorrowersDashboard/', views.get_borrowers_dashboard, name='get_borrowers_dashboard'),
    path('getUserAnalytics/', views.get_user_analytics, name='get_user_analytics'),
    path('getUserCurrentLoans/', views.get_user_current_loans, name='get_user_current_loans'),
    path('getUserBorrowingHistory/', views.get_user_borrowing_history, name='get_user_borrowing_history'),
    path('libbyChat/', libby_views.libby_chat, name='libby_chat'),
]
