"""Optional "about you" answers. Fixed lists keep the data clean for analysis."""

DISTRICTS = [
    "Bagerhat", "Bandarban", "Barguna", "Barishal", "Bhola", "Bogura", "Brahmanbaria", "Chandpur",
    "Chapainawabganj", "Chattogram", "Chuadanga", "Cumilla", "Cox's Bazar", "Dhaka", "Dinajpur",
    "Faridpur", "Feni", "Gaibandha", "Gazipur", "Gopalganj", "Habiganj", "Jamalpur", "Jashore",
    "Jhalokathi", "Jhenaidah", "Joypurhat", "Khagrachhari", "Khulna", "Kishoreganj", "Kurigram",
    "Kushtia", "Lakshmipur", "Lalmonirhat", "Madaripur", "Magura", "Manikganj", "Meherpur",
    "Moulvibazar", "Munshiganj", "Mymensingh", "Naogaon", "Narail", "Narayanganj", "Narsingdi",
    "Natore", "Netrokona", "Nilphamari", "Noakhali", "Pabna", "Panchagarh", "Patuakhali", "Pirojpur",
    "Rajbari", "Rajshahi", "Rangamati", "Rangpur", "Satkhira", "Shariatpur", "Sherpur", "Sirajganj",
    "Sunamganj", "Sylhet", "Tangail", "Thakurgaon",
]
OCCUPATIONS = ["University student", "College student", "Job seeker", "Job holder", "Teacher", "Other"]
TARGET_EXAMS = ["BCS", "Bank job", "Primary teacher", "NTRCA / teacher registration",
                "University admission", "Course / class exam", "Other"]
BOUGHT_FROM = ["Bookshop", "Online", "Book fair", "Coaching / teacher", "Friend", "Other"]

FIELDS = {"district": DISTRICTS, "occupation": OCCUPATIONS,
          "target_exam": TARGET_EXAMS, "bought_from": BOUGHT_FROM}


def clean(field: str, value):
    """Return the value only if it is one of the allowed answers, else None."""
    return value if isinstance(value, str) and value in FIELDS[field] else None
