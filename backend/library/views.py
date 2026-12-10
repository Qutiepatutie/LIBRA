import csv
import io
import logging
from .permissions import IsAdminRole
from django.http import HttpResponse
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.core.exceptions import ValidationError
from django.db.models import F

from rest_framework.decorators import api_view, permission_classes, parser_classes
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination

from .models import BookCopy, Books, BorrowRecords, UserProfile, RoomReservation, AttendanceRecords, StatusChoices, ItemType
from .serializers import AllBorrowRecordSerializer, UserBorrowRecordSerializer, BooksSerializer, AddBooksSerializer, RoomReservationSerializer, AttendanceSerializer
from .serializers import CopyFieldsSerializer, CopyRefSerializer, CopySerializer
from .serializers import DashboardLoanSerializer, DashboardPageQuerySerializer, CirculationQuerySerializer, BorrowersQuerySerializer
from .copies import HOLD_STATUSES, assign_copy, available_copies, catalog_books, next_copy_number, with_availability
from .recommender.build import rebuild_recommendations
from .recommender.serve import recommendations_for
from . import admin_analytics, inventory_analytics, borrower_analytics, user_analytics
from .image_upload import upload_book_cover,delete_book_cover

COPY_FIELDS = ("accession_number", "condition", "date_acquired")

logger = logging.getLogger(__name__)
recommender_logger = logging.getLogger("library.recommender")

def _refresh_recommendations():
    """Rebuild the recommendations after a catalog change; a failed rebuild never fails the save."""
    try:
        rebuild_recommendations()
    except Exception:
        recommender_logger.exception("recommendation rebuild failed")

def _is_admin(request):
    # The same JWT role test the admin-only endpoints use.
    return IsAdminRole().has_permission(request, None)

def _own_profile(request):
    try:
        return request.user.profile
    except UserProfile.DoesNotExist:
        return None

def _borrower_profile(request, key, denied_message):
    """Return (profile, error response) for whose loans this request acts on.

    The caller's own profile by default. A student may name only themselves; an admin may name anyone.
    """
    own = _own_profile(request)
    requested = request.data.get(key)

    if requested in (None, "") or (own and str(requested) == own.id_number):
        profile = own
    elif not _is_admin(request):
        return None, Response({"message": denied_message}, status=status.HTTP_403_FORBIDDEN)
    else:
        profile = UserProfile.objects.filter(id_number=requested).first()

    if profile is None:
        return None, Response({"message":"User not found"}, status=status.HTTP_404_NOT_FOUND)
    return profile, None

def _copy_payload(copy):
    return CopySerializer(with_availability(BookCopy.objects.filter(pk=copy.pk)).get()).data

def _copy_fields(request):
    # A null means "not given", so the model default applies instead of "Invalid condition".
    return {field: request.data[field] for field in COPY_FIELDS if request.data.get(field) is not None}

def _first_error(serializer):
    first_errors = next(iter(serializer.errors.values()))
    return Response({"message": first_errors[0], "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

def _accession_taken():
    return Response({"message": "Accession number already exists"}, status=status.HTTP_400_BAD_REQUEST)

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_books(request):
    books = catalog_books(Books.objects.filter(is_archived=False))

    serializer = BooksSerializer(books, many=True)
    return Response({"data": serializer.data}, status=status.HTTP_200_OK)

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_recommendations(request):
    try:
        book_id = int(request.query_params.get("book_id"))
    except (TypeError, ValueError):
        return Response({"message": "Missing book_id"}, status=status.HTTP_400_BAD_REQUEST)

    book = Books.objects.filter(pk=book_id, is_archived=False).first()
    if book is None:
        return Response({"message": "Book not found"}, status=status.HTTP_404_NOT_FOUND)

    return Response({"data": recommendations_for(book, include_score=_is_admin(request))}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated, IsAdminRole])
@parser_classes([MultiPartParser, FormParser])
def add_books(request):
    call_number = request.data.get("call_number")
    isbn = request.data.get("isbn")
    title = request.data.get("title")
    author = request.data.get("author")

    # ISBN is optional for theses; AddBooksSerializer requires it for books.
    if not all([call_number, title, author]):
        return Response({'message': 'Missing important fields'}, status=status.HTTP_400_BAD_REQUEST)

    book = Books.objects.filter(call_number=call_number, isbn=isbn).first()

    if book:
        if book.is_archived:
            book.is_archived = False
            book.save(update_fields=["is_archived"])
            _refresh_recommendations()

            return Response({'message':'Book Successfully Added!'}, status=status.HTTP_200_OK)
            
        return Response({'message': 'Book already exists'}, status=status.HTTP_400_BAD_REQUEST)

    data = request.data.copy()
    data.pop("cover_image", None)

    provided_cover_url = data.get("cover_url")

    serializer = AddBooksSerializer(data=data)
    
    if not serializer.is_valid():
        return _first_error(serializer)

    copy_serializer = CopyFieldsSerializer(data=_copy_fields(request))

    if not copy_serializer.is_valid():
        return _first_error(copy_serializer)

    image = request.FILES.get("cover_image")
    cover_url = provided_cover_url
    cover_path = None

    if image:
        try:
            cover_url, cover_path = upload_book_cover(image)
        except ValidationError as err:
            return Response(
                {"message": str(err)},
                status=status.HTTP_400_BAD_REQUEST
            )
            
        except Exception:
            return Response(
                {"message": "Failed to upload book cover"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
            
    # A title is never stored without its first copy.
    try:
        with transaction.atomic():
            book = serializer.save(cover_url=cover_url)
            copy_serializer.save(book=book, copy_number=1)
    except IntegrityError:
        if cover_path:
            delete_book_cover(cover_path)
        
        # Another request took the ISBN, call number or accession number after validation.
        return Response({'message': 'Book already exists'}, status=status.HTTP_400_BAD_REQUEST)

    except Exception:
        if cover_path:
            delete_book_cover(cover_path)

        raise

    _refresh_recommendations()

    return Response({'message':'Book Successfully Added!'}, status=status.HTTP_201_CREATED)

def _requested_id(request, key):
    try:
        return int(request.data.get(key))
    except (TypeError, ValueError):
        return None

def _requested_book_id(request):
    """Items are identified by primary key: theses may lack an ISBN and call numbers can be edited."""
    return _requested_id(request, "book_id")

def _missing_book_id():
    return Response({"message": "Missing book_id"}, status=status.HTTP_400_BAD_REQUEST)

@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsAdminRole])
def edit_book(request):
    book_id = _requested_book_id(request)

    if book_id is None:
        return _missing_book_id()

    try:
        book = Books.objects.get(pk=book_id)
    except Books.DoesNotExist:
        return Response({"message":"Book does not exist"}, status=status.HTTP_404_NOT_FOUND)

    new_call_number = request.data.get("call_number")

    if new_call_number and Books.objects.exclude(pk=book.pk).filter(call_number=new_call_number).exists():
        return Response({"message":"Call number already exists"}, status=status.HTTP_400_BAD_REQUEST)

    # Title fields only: condition and acquisition date belong to a copy (editCopy/).
    # item_type matches addBook/; itemType is still read for older callers.
    item_type = request.data.get("item_type", request.data.get("itemType", book.item_type))
    if item_type not in ItemType.values:
        return Response({"message":"Invalid item type"}, status=status.HTTP_400_BAD_REQUEST)

    text_before = (book.title, book.author, book.tags, book.description, book.call_number)

    book.description = request.data.get("description", book.description)
    book.title = request.data.get("title", book.title)
    book.author = request.data.get("author", book.author)
    book.call_number = new_call_number or book.call_number
    book.pages = request.data.get("pages", book.pages)
    book.publisher = request.data.get("publisher", book.publisher)
    book.year_published = request.data.get("year_published", book.year_published)
    book.tags = request.data.get("tags", book.tags)
    book.item_type = item_type

    book.save()

    if (book.title, book.author, book.tags, book.description, book.call_number) != text_before:
        _refresh_recommendations()

    return Response ({"message":"Book Successfully Edited"}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated, IsAdminRole])
def remove_book(request):
    book_id = _requested_book_id(request)

    if book_id is None:
        return _missing_book_id()

    try:
        book = Books.objects.get(pk=book_id)
    except Books.DoesNotExist:
        return Response({"message":"Book not found"}, status=status.HTTP_404_NOT_FOUND)

    book.is_archived = True
    book.save(update_fields=["is_archived"])
    _refresh_recommendations()

    return Response({"message":"Book successfully removed"}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated, IsAdminRole])
def add_copy(request):
    book_id = _requested_book_id(request)

    if book_id is None:
        return _missing_book_id()

    try:
        with transaction.atomic():
            # Lock the title so two concurrent adds cannot both take the same next copy number.
            book = Books.objects.select_for_update().filter(pk=book_id).first()
            if book is None:
                return Response({"message":"Book not found"}, status=status.HTTP_404_NOT_FOUND)
            if book.is_archived:
                return Response({"message":"Book is archived"}, status=status.HTTP_400_BAD_REQUEST)

            serializer = CopyFieldsSerializer(data=_copy_fields(request))
            if not serializer.is_valid():
                return _first_error(serializer)

            copy = serializer.save(book=book, copy_number=next_copy_number(book))
    except IntegrityError:
        return _accession_taken()

    return Response({"message":"Copy added", "copy":_copy_payload(copy)}, status=status.HTTP_201_CREATED)

def _requested_copy(request):
    """Return (copy, error response)."""
    copy_id = _requested_id(request, "copy_id")
    if copy_id is None:
        return None, Response({"message":"Missing copy_id"}, status=status.HTTP_400_BAD_REQUEST)

    copy = BookCopy.objects.filter(pk=copy_id).first()
    if copy is None:
        return None, Response({"message":"Copy not found"}, status=status.HTTP_404_NOT_FOUND)
    return copy, None

@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsAdminRole])
def edit_copy(request):
    copy, error = _requested_copy(request)
    if error:
        return error

    serializer = CopyFieldsSerializer(copy, data=_copy_fields(request), partial=True)
    if not serializer.is_valid():
        return _first_error(serializer)

    try:
        with transaction.atomic():
            serializer.save()
    except IntegrityError:
        return _accession_taken()

    return Response({"message":"Copy successfully edited", "copy":_copy_payload(copy)}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated, IsAdminRole])
def remove_copy(request):
    copy, error = _requested_copy(request)
    if error:
        return error

    with transaction.atomic():
        # The same title lock as assign_copy, so a borrow cannot take this copy between check and archive.
        Books.objects.select_for_update().filter(pk=copy.book_id).first()
        if copy.loans.filter(status__in=HOLD_STATUSES).exists():
            return Response({"message":"Copy is on loan"}, status=status.HTTP_400_BAD_REQUEST)

        # Archived, not deleted, so its loan history survives.
        copy.is_archived = True
        copy.save(update_fields=["is_archived"])

    return Response({"message":"Copy successfully removed"}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def borrow_book(request):
    book_id = _requested_book_id(request)

    user, error = _borrower_profile(request, "id_number", "You can only borrow for yourself")
    if error:
        return error

    if book_id is None:
        return _missing_book_id()

    with transaction.atomic():
        # Lock the title first so a double submit cannot pass the per-user check twice.
        book = Books.objects.select_for_update().filter(pk=book_id).first()
        if book is None:
            return Response({"message":"Book not found"}, status=status.HTTP_404_NOT_FOUND)

        if book.is_archived:
            return Response({"message":"Book is archived and cannot be borrowed"}, status=status.HTTP_400_BAD_REQUEST)

        if BorrowRecords.objects.filter(user=user, copy__book=book, status__in=HOLD_STATUSES).exists():
            return Response({"message":"You already have a request or loan for this book"}, status=status.HTTP_400_BAD_REQUEST)

        copy = assign_copy(book)
        if copy is None:
            return Response({"message":"All copies are currently borrowed"}, status=status.HTTP_400_BAD_REQUEST)

        loan = BorrowRecords.objects.create(
            status = StatusChoices.PENDING,
            user = user,
            copy = copy
        )

    return Response({
        "message":"Book successfully borrowed",
        "loan_id": loan.pk,
        "copy": CopyRefSerializer(copy).data,
    }, status=status.HTTP_200_OK)
    
def update_borrow_status():
    now = timezone.localdate()

    BorrowRecords.objects.filter(
        status=StatusChoices.ACTIVE,
        due_date=now,
        return_date__isnull=True
    ).update(
        status=StatusChoices.DUE,
    )
    
    BorrowRecords.objects.filter(
        status__in=[
            StatusChoices.ACTIVE,
            StatusChoices.DUE
        ],
        due_date__lt=now,
        return_date__isnull=True
    ).update(
        status=StatusChoices.OVERDUE,
    )

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_user_borrowed_books(request):
    user, error = _borrower_profile(request, "id", "You can only view your own loans")
    if error:
        return error
        
    update_borrow_status()

    borrowed_books = BorrowRecords.objects.filter(user=user, return_date__isnull=True).select_related("copy__book")
    serializer = UserBorrowRecordSerializer(borrowed_books, many=True)

    return Response({"books": serializer.data}, status=status.HTTP_200_OK)

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_all_borrowed_books(request):
    update_borrow_status()
    
    records = BorrowRecords.objects.filter(user__user__isnull=False).select_related("user__user", "copy__book")
    if not _is_admin(request):
        # Students see only their own loans; an account with no profile has none.
        own = _own_profile(request)
        records = records.filter(user=own) if own else records.none()
    serializer = AllBorrowRecordSerializer(records, many=True)

    return Response({
        "message": "Borrowed books fetched successfully",
        "data":serializer.data
    }, status=status.HTTP_200_OK)

# TO FIX
# You can do this in frontend
# Just export the table contents
@api_view(["GET"])
@permission_classes([IsAuthenticated, IsAdminRole])
def export_borrowed_books_csv(request):
    try:
        records = BorrowRecords.objects.filter(
            user__user__isnull=False
        ).select_related("user__user", "copy__book")

        buffer = io.StringIO()
        writer = csv.writer(buffer)

        # Header row
        writer.writerow([
            'Record ID',
            'Status',
            'Borrow Date',
            'Due Date',
            'Return Date',
            # User fields
            'User ID Number',
            'First Name',
            'Middle Name',
            'Last Name',
            'Email',
            'Program',
            # Book fields
            'Book Title',
            'ISBN',
            'Call Number',
            # Copy fields, appended so existing column positions do not move
            'Copy Number',
            'Accession Number',
        ])

        for r in records:
            writer.writerow([
                r.pk,
                r.status,
                r.borrow_date.strftime('%Y-%m-%d %H:%M') if r.borrow_date else '',
                r.due_date.isoformat() if r.due_date else '',
                r.return_date.isoformat() if r.return_date else '',
                # User fields
                r.user.id_number,
                r.user.first_name,
                r.user.middle_name or '',
                r.user.last_name,
                r.user.user.email,
                r.user.program or '',
                # Book fields
                r.book.title,
                r.book.isbn,
                r.book.call_number,
                # Copy fields
                r.copy.copy_number,
                r.copy.accession_number,
            ])
        current_date = timezone.now().strftime('%Y_%m_%d_%H%M')
        response = HttpResponse(buffer.getvalue(), content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="borrowed_books_{current_date}.csv"'
        return response

    except Exception:
        # Logged for us; the client never sees internals.
        logger.exception("CSV export failed")
        return Response({"message": "CSV export failed"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

def _requested_loan_id(request):
    """Several borrowers can hold copies of one title, so a loan is identified by its own id."""
    return _requested_id(request, "loan_id")

def _missing_loan_id():
    return Response({"message": "Missing loan_id"}, status=status.HTTP_400_BAD_REQUEST)

@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsAdminRole])
def accept_borrowed_book(request):
    loan_id = _requested_loan_id(request)
    if loan_id is None:
        return _missing_loan_id()

    qr_token = request.data.get("qr_token")

    if not qr_token:
        return Response({
            "message": "QR code is required"
        }, status=status.HTTP_400_BAD_REQUEST)
    
    # Only a pending request can be accepted; cancelled ones also have no return date.
    book_record = BorrowRecords.objects.filter(
        pk=loan_id, status=StatusChoices.PENDING
    ).first()
    
    if not book_record:
        return Response({"message":"Book not found"}, status=status.HTTP_404_NOT_FOUND)


    if qr_token != book_record.user.qr_token:
        return Response({
            "message":"QR code doesn't match borrower"
        }, status=status.HTTP_400_BAD_REQUEST)

    book_record.borrow_date = timezone.now()
    book_record.due_date = user_analytics.library_today(book_record.borrow_date) + timezone.timedelta(days=7)
    book_record.status = StatusChoices.ACTIVE

    book_record.save()

    return Response({
        "message":"Borrower Accepted",
        "book" : {
                "status": book_record.status,
                "due_date":book_record.due_date.isoformat(),
            }
        }, status=status.HTTP_200_OK)

@api_view(["PUT"])
@permission_classes([IsAuthenticated, IsAdminRole])
def return_book(request):
    loan_id = _requested_loan_id(request)
    if loan_id is None:
        return _missing_loan_id()

    qr_token = request.data.get("qr_token")

    if not qr_token:
        return Response({
            "message": "QR code is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    book = BorrowRecords.objects.filter(
        pk=loan_id,
        status__in=user_analytics.OPEN_STATUSES,
        return_date__isnull=True
    ).first()

    if not book:
        return Response({"message": "No active book found"}, status=status.HTTP_404_NOT_FOUND)
        
    if qr_token != book.user.qr_token:
        return Response({
            "message":"QR code doesn't match borrower"
        }, status=status.HTTP_400_BAD_REQUEST)

    book.status = StatusChoices.RETURNED

    book.return_date = user_analytics.library_today()
    book.save()

    return Response({"message": "Book returned successfully"}, status=status.HTTP_200_OK)

@api_view(["PUT"])
@permission_classes([IsAuthenticated])
def cancel_borrowed_book(request):
    loan_id = _requested_loan_id(request)
    if loan_id is None:
        return _missing_loan_id()

    book = BorrowRecords.objects.filter(pk=loan_id).first()

    # Ownership before status, so a student cannot probe the state of other people's loans.
    # A profile's primary key is its login's, so the owner's loan has user_id == request.user.pk.
    if book and not _is_admin(request) and book.user_id != request.user.pk:
        return Response({"message": "You can only cancel your own request"}, status=status.HTTP_403_FORBIDDEN)

    if not book or book.return_date is not None or book.status != StatusChoices.PENDING:
        return Response({"message": "No active book found"}, status=status.HTTP_404_NOT_FOUND)

    book.status = StatusChoices.CANCELLED
    book.save()

    return Response({"message": "Book borrow cancelled successfully"}, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def reserve_room(request):
    try:
        user = request.user.profile
    except UserProfile.DoesNotExist:
        return Response({"message":"User not found"}, status=status.HTTP_404_NOT_FOUND)

    if RoomReservation.objects.filter(user=user, status=(StatusChoices.PENDING)):
        return Response({"message":"You cannot reserve 2 or more room at a time"}, status=status.HTTP_400_BAD_REQUEST)
    
    serializer = RoomReservationSerializer(data=request.data)

    if not serializer.is_valid():
        return Response({
            "message": "Invalid request",
            "errors": serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    serializer.save(user=user)
    return Response({
        "message": "Room Reserved Successfully",
        "data": serializer.data,
    }, status=status.HTTP_201_CREATED)
    
@api_view(["PUT"])
@permission_classes([IsAuthenticated])
def accept_reserved_room(request):
    start_time = request.data.get("start_time")
    end_time = request.data.get("end_time")
    
    try:
        reservation = RoomReservation.objects.get(
            start_time=start_time,
            end_time=end_time,
            status=StatusChoices.PENDING
        ) 
        
    except RoomReservation.DoesNotExist:
            return Response({
                "message":"Reservation not found"
            }, status=status.HTTP_404_NOT_FOUND)

    reservation.status = StatusChoices.ACTIVE
    
    reservation.save(update_fields=["status", "updated_at"])

    return Response({
        "message": "Current room reservation is now active",
    }, status=status.HTTP_200_OK)

@api_view(["PUT"])
@permission_classes([IsAuthenticated])
def cancel_reserved_room(request):
    start_time = request.data.get("start_time")
    end_time = request.data.get("end_time")
    
    try:
        reservation = RoomReservation.objects.get(
            start_time=start_time,
            end_time=end_time,
            status=StatusChoices.PENDING
        ) 
        
    except RoomReservation.DoesNotExist:
            return Response({
                "message":"Reservation not found"
            }, status=status.HTTP_404_NOT_FOUND)

    reservation.status = StatusChoices.CANCELLED
    
    reservation.save(update_fields=["status", "updated_at"])

    return Response({
        "message": "Current room reservation is Cancelled",
    }, status=status.HTTP_200_OK)


def update_expired_reservation():
    now = timezone.localtime().time()

    RoomReservation.objects.filter(
        status=StatusChoices.ACTIVE,
        end_time__lte=now
    ).update(
        status=StatusChoices.COMPLETED,
        updated_at=timezone.now()
    )

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_user_reserved_rooms(request):
    update_expired_reservation()
    
    try:
        user = request.user.profile
    except UserProfile.DoesNotExist:
        return Response({"message":"User not found"}, status=status.HTTP_404_NOT_FOUND)
    
    reserved_rooms = RoomReservation.objects.filter(user=user, status__in=[StatusChoices.PENDING, StatusChoices.ACTIVE])
    serializer = RoomReservationSerializer(reserved_rooms, many=True)

    return Response({
        "message": "Reserved room fetched successfully",
        "data": serializer.data
    }, status=status.HTTP_200_OK)

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_all_reserved_rooms(request):
    update_expired_reservation()
    # if request.user.role != 'admin':
    #     return Response({
    #         "message":"Permission Denied"
    #     }, status=status.HTTP_403_FORBIDDEN)
        
    reserved_rooms = RoomReservation.objects.all()
    serializer = RoomReservationSerializer(reserved_rooms, many=True)

    return Response({
        "message": "Reserved room fetched successfully",
        "data": serializer.data
    }, status=status.HTTP_200_OK)

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def record_attendance(request):
    id_number = request.data.get("id_number")
    qr_token = request.data.get("qr_token")

    if qr_token:
        user = UserProfile.objects.filter(qr_token=qr_token).first()

        if not user:
            return Response({
                "message": "Invalid QR Code"
            }, status=status.HTTP_400_BAD_REQUEST)
            
        attendance = AttendanceRecords.objects.create(user=user)

    elif id_number:
        user = UserProfile.objects.filter(id_number=id_number).first()
        
        if user:
            attendance = AttendanceRecords.objects.create(user=user)
        else:
            attendance = AttendanceRecords.objects.create(guest_id=id_number)
    else:
        return Response({
            "message": "ID Number or QR Code is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    serializer = AttendanceSerializer(attendance)

    return Response({
        "message": "Attendance recorded",
        "data": serializer.data,
    }, status=status.HTTP_201_CREATED)

@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_attendance_log(request):
    attendance_log = AttendanceRecords.objects.all()
    serializer = AttendanceSerializer(attendance_log, many=True)

    return Response({
        "message": "Attendance log fetched successfully",
        "data": serializer.data
    }, status=status.HTTP_200_OK)

@api_view(['GET'])
@permission_classes([IsAuthenticated, IsAdminRole])
def get_circulation_dashboard(request):
    query = CirculationQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    return Response(admin_analytics.circulation_dashboard(query.validated_data, timezone.now()))


@api_view(['GET'])
@permission_classes([IsAuthenticated, IsAdminRole])
def get_inventory_dashboard(request):
    return Response(inventory_analytics.inventory_dashboard(timezone.now()))
  
@api_view(['GET'])
@permission_classes([IsAuthenticated, IsAdminRole])
def get_borrowers_dashboard(request):
    query = BorrowersQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    return Response(borrower_analytics.borrowers_dashboard(query.validated_data, timezone.now()))


def _dashboard_profile(request):
    try:
        return request.user.profile
    except UserProfile.DoesNotExist:
        raise NotFound('User profile not found.')


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_user_analytics(request):
    profile = _dashboard_profile(request)
    return Response(user_analytics.dashboard(profile, timezone.now()))


def _dashboard_loan_page(request, loans, now, summary=None):
    query = DashboardPageQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    paginator = PageNumberPagination()
    paginator.page_size = query.validated_data['page_size']
    loans = loans.select_related('copy__book', 'fine').order_by(F('borrow_date').desc(nulls_last=True), '-pk')
    page = paginator.paginate_queryset(loans, request)
    serializer = DashboardLoanSerializer(page, many=True, context={'today': user_analytics.library_today(now)})
    response = paginator.get_paginated_response(serializer.data)
    if summary is not None:
        response.data['summary'] = summary
    return response


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_user_current_loans(request):
    profile = _dashboard_profile(request)
    now = timezone.now()
    return _dashboard_loan_page(request, user_analytics.current_loans(profile, now), now)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_user_borrowing_history(request):
    profile = _dashboard_profile(request)
    now = timezone.now()
    return _dashboard_loan_page(
        request, user_analytics.actual_loans(profile, now), now,
        summary=user_analytics.history_summary(profile, now),
    )
